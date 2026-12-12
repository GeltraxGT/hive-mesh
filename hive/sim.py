"""Hive Mesh simulation: programmatic peers, real protocol rules.

Honest labelling: this is a *simulation*. Peers are in-process objects
implementing the Slice A protocol rules (content-addressed chunks, verified
caching, score/latency-weighted holder selection). There is no real WebRTC,
no NAT traversal and no network transport.

Model (binding, per CONTRACT.md)
--------------------------------
- Peers start with empty caches. The origin holds every chunk of every asset.
- Each request is made by a uniformly random *online* peer for an asset
  chosen with Zipf-ish popularity (weight ``1 / (rank + 1)``; asset-00 is
  the most popular).
- Per chunk, in order: the requester's own cache, else a holder peer chosen
  by :func:`hive.node.select_peer`, else the origin if it is still alive,
  else the chunk (and therefore the request) fails.
- The requester caches every fetched chunk via ``Peer.store_chunk``, which
  verifies the chunk hash against its content id, so a poisoning peer cannot
  inject bad bytes. A request counts as fulfilled only when
  :func:`hive.content.assemble` reconstructs the asset and its hash matches
  the manifest.
- The origin dies once ``origin_kill_fraction`` of the requests have been
  issued: requests with index ``>= int(requests * origin_kill_fraction)``
  run with a dead origin. At kill time, ``churn_fraction`` of the peers go
  offline (chosen with the simulation RNG) and neither serve nor request.
- Holder discovery is perfect (a global holder index, as a DHT lookup would
  approximate) and peer caches are unbounded (no eviction). Both are
  optimistic assumptions and are stated as such: a chunk is fetched from
  the origin at most once before the kill, because after the first fetch
  some peer holds it. Read the metrics as an upper bound for a real mesh,
  where discovery misses, cache eviction and peer departure between
  requests would all lower availability and hit rate.

Latency model (documented, deliberately simple)
-----------------------------------------------
Chunks of one request are fetched in parallel (pipelined), so a request's
latency is the slowest chunk's latency:

- self-cache hit: ``SELF_CACHE_LATENCY_MS`` (1 ms) for the whole request if
  every chunk is local, otherwise it never dominates the max;
- peer fetch: holder ``latency_ms`` + ``chunk_bytes / PEER_BANDWIDTH``;
- origin fetch: ``origin_latency_ms`` + ``chunk_bytes / ORIGIN_BANDWIDTH``.

Peer base latencies are drawn uniformly from 8-55 ms. Bandwidths are
1,500 bytes/ms from a peer (~12 Mbit/s) and 6,000 bytes/ms from the origin
(~48 Mbit/s): the origin has more bandwidth but a much higher base latency.

Baseline: every request served by the origin alone (origin never dies, no
peer cache), latency ``origin_latency_ms + asset_bytes / ORIGIN_BANDWIDTH``
per request, bytes = sum of requested asset sizes.

Metrics (exact keys, per CONTRACT.md)
-------------------------------------
``origin_requests`` / ``peer_requests`` count *chunk* fetches from each
source (a single asset request can mix self, peer and origin chunks).
``hit_rate`` is the peer share of network chunk fetches,
``peer_requests / (peer_requests + origin_requests)`` (0.0 if there were
none). ``availability_after_kill`` is
``fulfilled_after_kill / requests_after_kill`` (0.0 if no request ran after
the kill). ``mean_latency_ms`` / ``p95_latency_ms`` cover fulfilled
requests only (nearest-rank p95; 0.0 if none fulfilled).
``origin_load_reduction_pct`` is
``100 * (1 - origin_bytes / baseline_origin_bytes)`` (0.0 if the baseline
is empty). Everything is deterministic for a given ``seed``: one
``random.Random(seed)`` drives site generation, peer latencies, requester
and asset choice, holder selection and churn, in that order.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

from hive.content import assemble, build_manifest, make_asset
from hive.node import Peer, select_peer

__all__ = ["SimConfig", "generate_site", "run_simulation"]

# Latency model constants (see module docstring).
PEER_BANDWIDTH_BYTES_PER_MS = 1500.0
ORIGIN_BANDWIDTH_BYTES_PER_MS = 6000.0
SELF_CACHE_LATENCY_MS = 1.0
PEER_LATENCY_MIN_MS = 8.0
PEER_LATENCY_MAX_MS = 55.0

# Site generation: asset sizes log-uniform in [8 KiB, 256 KiB].
_MIN_ASSET_BYTES = 8192
_MAX_ASSET_LOG2_SPAN = 5.0  # 8 KiB * 2**5 = 256 KiB


@dataclass
class SimConfig:
    """Simulation parameters (defaults per CONTRACT.md)."""

    peers: int = 100
    requests: int = 2000
    assets: int = 20
    seed: int = 42
    origin_kill_fraction: float = 0.5
    churn_fraction: float = 0.0
    origin_latency_ms: float = 80.0

    def validate(self) -> None:
        """Raise ``ValueError`` on any out-of-range parameter."""
        if self.peers < 1:
            raise ValueError("peers must be >= 1")
        if self.requests < 0:
            raise ValueError("requests must be >= 0")
        if self.assets < 1:
            raise ValueError("assets must be >= 1")
        if not 0.0 <= self.origin_kill_fraction <= 1.0:
            raise ValueError("origin_kill_fraction must be in [0, 1]")
        if not 0.0 <= self.churn_fraction <= 1.0:
            raise ValueError("churn_fraction must be in [0, 1]")
        if self.origin_latency_ms < 0:
            raise ValueError("origin_latency_ms must be >= 0")


def generate_site(rng: random.Random, asset_count: int) -> dict[str, bytes]:
    """Return a deterministic fake site: ``asset_count`` assets.

    Paths are ``/assets/asset-00.bin`` ... in popularity rank order (rank 0
    is the most requested under the Zipf-ish choice in
    :func:`run_simulation`). Sizes are log-uniform in [8 KiB, 256 KiB] and
    content is drawn from ``rng``, so the same ``rng`` state always yields
    the same site.
    """
    if asset_count < 1:
        raise ValueError("asset_count must be >= 1")
    site: dict[str, bytes] = {}
    for i in range(asset_count):
        size = int(_MIN_ASSET_BYTES * (2.0 ** rng.uniform(0.0, _MAX_ASSET_LOG2_SPAN)))
        site[f"/assets/asset-{i:02d}.bin"] = rng.randbytes(size)
    return site


def _p95(values: list[float]) -> float:
    """Nearest-rank 95th percentile; 0.0 for an empty sample."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, math.ceil(0.95 * len(ordered)))
    return ordered[rank - 1]


def run_simulation(config: SimConfig) -> dict:
    """Run one deterministic simulation and return the contract metrics."""
    config.validate()
    rng = random.Random(config.seed)

    site = generate_site(rng, config.assets)
    manifest = build_manifest(site)
    assets = {path: make_asset(path, data) for path, data in site.items()}
    # The origin's chunk store: every chunk of every asset.
    origin_chunks: dict[str, bytes] = {}
    for asset in assets.values():
        for chunk in asset.chunks:
            origin_chunks[chunk.id] = chunk.data

    peers = [
        Peer(
            id=f"peer-{i:03d}",
            latency_ms=rng.uniform(PEER_LATENCY_MIN_MS, PEER_LATENCY_MAX_MS),
            online=True,
            cache={},
        )
        for i in range(config.peers)
    ]

    paths = list(site)  # rank order: asset-00 most popular
    weights = [1.0 / (rank + 1) for rank in range(len(paths))]

    kill_index = int(config.requests * config.origin_kill_fraction)
    origin_alive = True
    churn_applied = False

    origin_requests = 0
    origin_bytes = 0
    peer_requests = 0
    peer_bytes = 0
    fulfilled = 0
    requests_after_kill = 0
    fulfilled_after_kill = 0
    baseline_origin_bytes = 0
    baseline_latencies: list[float] = []
    latencies: list[float] = []

    for index in range(config.requests):
        if index >= kill_index and origin_alive:
            # Origin dies; churn takes a slice of peers offline with it.
            origin_alive = False
            if not churn_applied:
                churn_applied = True
                churn_count = int(round(config.churn_fraction * len(peers)))
                if churn_count:
                    for peer in rng.sample(peers, churn_count):
                        peer.online = False
        after_kill = not origin_alive
        if after_kill:
            requests_after_kill += 1

        path = rng.choices(paths, weights=weights, k=1)[0]
        asset = assets[path]
        baseline_origin_bytes += len(asset.data)
        baseline_latencies.append(
            config.origin_latency_ms
            + len(asset.data) / ORIGIN_BANDWIDTH_BYTES_PER_MS
        )

        online_peers = [peer for peer in peers if peer.online]
        if not online_peers:
            continue  # nobody left to even make the request: it fails
        requester = rng.choice(online_peers)

        request_latency = SELF_CACHE_LATENCY_MS
        complete = True
        for chunk in asset.chunks:
            if requester.has(chunk.id):
                continue  # self-cache hit: no network fetch
            holder = select_peer(peers, chunk.id, rng)
            data = holder.get_chunk(chunk.id) if holder is not None else None
            if holder is not None and data is not None:
                fetch_latency = (
                    holder.latency_ms + len(data) / PEER_BANDWIDTH_BYTES_PER_MS
                )
                if requester.store_chunk(chunk.id, data):
                    holder.record_success(fetch_latency)
                    peer_requests += 1
                    peer_bytes += len(data)
                    request_latency = max(request_latency, fetch_latency)
                    continue
                # Hash mismatch: poisoning attempt, rejected by store_chunk.
                holder.record_failure()
            elif holder is not None:
                holder.record_failure()
            if origin_alive:
                data = origin_chunks[chunk.id]
                fetch_latency = (
                    config.origin_latency_ms
                    + len(data) / ORIGIN_BANDWIDTH_BYTES_PER_MS
                )
                if not requester.store_chunk(chunk.id, data):
                    complete = False  # origin served corrupt bytes: fail
                    break
                origin_requests += 1
                origin_bytes += len(data)
                request_latency = max(request_latency, fetch_latency)
            else:
                complete = False  # no holder, origin dead: chunk unavailable
                break

        # Fulfilled only if the asset reconstructs and verifies end to end.
        if complete and assemble(requester.cache, manifest.assets[path]) is not None:
            fulfilled += 1
            if after_kill:
                fulfilled_after_kill += 1
            latencies.append(request_latency)

    network_fetches = peer_requests + origin_requests
    return {
        "peers": config.peers,
        "requests": config.requests,
        "assets": config.assets,
        "seed": config.seed,
        "origin_requests": origin_requests,
        "origin_bytes": origin_bytes,
        "peer_requests": peer_requests,
        "peer_bytes": peer_bytes,
        "fulfilled": fulfilled,
        "requests_after_kill": requests_after_kill,
        "fulfilled_after_kill": fulfilled_after_kill,
        "availability_after_kill": (
            fulfilled_after_kill / requests_after_kill
            if requests_after_kill
            else 0.0
        ),
        "hit_rate": peer_requests / network_fetches if network_fetches else 0.0,
        "mean_latency_ms": (
            sum(latencies) / len(latencies) if latencies else 0.0
        ),
        "p95_latency_ms": _p95(latencies),
        "baseline_origin_bytes": baseline_origin_bytes,
        "origin_load_reduction_pct": (
            100.0 * (1.0 - origin_bytes / baseline_origin_bytes)
            if baseline_origin_bytes
            else 0.0
        ),
        "baseline_mean_latency_ms": (
            sum(baseline_latencies) / len(baseline_latencies)
            if baseline_latencies
            else 0.0
        ),
    }
