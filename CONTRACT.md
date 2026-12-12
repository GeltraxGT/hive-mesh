# Hive Mesh — Binding Build Contract

Out-of-box connections series. GeltraxGT only. Honest labelling everywhere:
**simulation — programmatic peers, real protocol rules; not real WebRTC.**

Idea: visitors relay for each other. Browsers cache site assets as
content-addressed chunks and serve them to other visitors, so the site
survives origin death. Proof-of-possession challenges audit peers, peer
scoring routes requests, content addressing makes every chunk verifiable.

## Slice ownership
- A (core): `hive/content.py`, `hive/node.py`, `tests/test_content.py`, `tests/test_node.py`
- B (sim/bench/CLI): `hive/sim.py`, `hive/cli.py`, `hive/__main__.py`, `bin/hive`,
  `benchmarks/bench.py`, `tests/test_sim.py`, `tests/test_cli.py`
- C (spec/demo): `SPEC.md`, `web/index.html`, `web/hive.css`, `web/hive.js`,
  `tests/test_web_contract.py`
- Coordinator: repo, PR sequencing/merging, integration (benchmark results,
  screenshots/GIF, README, Pages), final verification.

## Core API (Slice A, binding)
`hive/content.py`:
- `CHUNK_SIZE = 16384`
- `content_id(data: bytes) -> str` — sha256 hexdigest.
- `chunk_bytes(data, size=CHUNK_SIZE) -> list[bytes]`
- `Chunk` dataclass: `id: str`, `data: bytes`.
- `Asset` dataclass: `path: str`, `data: bytes`, `id: str`, `chunks: list[Chunk]`.
- `make_asset(path, data) -> Asset`
- `AssetMeta` dataclass: `path`, `id`, `size`, `chunk_ids: list[str]`.
- `Manifest` dataclass: `version: int`, `assets: dict[str, AssetMeta]`, `root: str`;
  `to_dict()`, `Manifest.from_dict(d)`, `verify_asset(path, data) -> bool`.
- `build_manifest(assets: dict[str, bytes], version=1) -> Manifest` — root is a
  Merkle-style hash over sorted asset ids (document exact construction).
- `assemble(chunk_map: dict[str, bytes], meta: AssetMeta) -> bytes | None` —
  returns data only if every chunk present, each chunk hash matches its id,
  and assembled hash matches `meta.id`; else None.

`hive/node.py`:
- `Peer` dataclass: `id: str`, `latency_ms: float`, `online: bool = True`,
  `cache: dict[str, bytes]`, `score: float = 1.0`, `served: int = 0`,
  `failed: int = 0`, `bytes_served: int = 0`.
- `Peer.has(chunk_id)`, `Peer.store_chunk(chunk_id, data) -> bool`
  (verifies `content_id(data) == chunk_id`, stores only on match),
  `Peer.get_chunk(chunk_id) -> bytes | None`.
- Proof of possession: `Peer.pop_challenge(chunk_id, nonce: bytes) -> str | None`
  returns `sha256(nonce + chunk_data).hexdigest()` if held, else None.
  `verify_pop(chunk_data: bytes, nonce: bytes, response: str) -> bool`
  constant-time compare. Document who can verify (a holder / origin spot-check)
  and that downloaders verify chunk hash against the manifest regardless.
- `Peer.record_success(latency_ms)`, `Peer.record_failure()` — update score
  (document formula; success raises, failure lowers, bounded).
- `select_peer(peers, chunk_id, rng, epsilon=0.1) -> Peer | None` — online
  holders only; score/latency-weighted choice with epsilon exploration;
  deterministic given `rng` (a `random.Random`).

## Simulation API (Slice B, binding)
`hive/sim.py`:
- `SimConfig` dataclass: `peers=100`, `requests=2000`, `assets=20`, `seed=42`,
  `origin_kill_fraction=0.5`, `churn_fraction=0.0`, `origin_latency_ms=80.0`.
- `generate_site(rng, asset_count) -> dict[str, bytes]` deterministic sizes/content.
- `run_simulation(config) -> dict` with keys: `peers`, `requests`, `assets`,
  `seed`, `origin_requests`, `origin_bytes`, `peer_requests`, `peer_bytes`,
  `fulfilled`, `requests_after_kill`, `fulfilled_after_kill`,
  `availability_after_kill`, `hit_rate`, `mean_latency_ms`, `p95_latency_ms`,
  `baseline_origin_bytes`, `origin_load_reduction_pct`,
  `baseline_mean_latency_ms`.
  Model: peers start empty; each request = random peer + Zipf-ish asset;
  per chunk choose a holder peer else origin if alive else fail; requester
  caches fetched chunks; origin dies after `origin_kill_fraction` of requests;
  `churn_fraction` of peers go offline at kill time. Latency model documented
  (peer latency + transfer vs origin latency + transfer). Baseline = every
  request served by origin (bytes + latency). Deterministic per seed.
- CLI `hive/cli.py`: `main(argv=None) -> int`; `sim` subcommand
  (`--peers --requests --assets --seed --churn --json`), exit 0/2/1.
  `hive/__main__.py`, executable `bin/hive`.
- `benchmarks/bench.py`: scenarios peers 10/50/200 (plus churn variant),
  prints table, writes `benchmarks/results.json` when run by coordinator.

## Spec + demo (Slice C, binding)
- `SPEC.md` RFC-style: abstract, terminology, content addressing, manifest,
  chunk exchange, proof of possession, peer scoring, origin-death behaviour,
  abuse model (free-riding, poisoning — content addressing defeats poisoning,
  Sybil/eclipse discussed not solved, privacy: peers see requested chunks),
  security considerations, honest limits (simulation, no real WebRTC/NAT).
- `web/` vanilla, zero external resources: canvas mesh graph (origin + peers),
  Kill Origin button — site keeps serving from peers; stats (origin load saved,
  availability, peer hits); reset; simulation label; loading state never blank;
  keyboard accessible; `prefers-reduced-motion` respected; status not colour-only.

## Verification bar
Unittest (3.10+3.12 CI), slice PRs merged only after green CI, issues closed on
merge, integration benchmark + screenshots/GIF, fresh-clone tests, live Pages 200.
Real PRs/issues only; no backdating.
