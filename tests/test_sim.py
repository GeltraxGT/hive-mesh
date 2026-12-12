"""Tests for hive.sim (Slice B).

Slice B was built in parallel with Slice A (hive/content.py, hive/node.py),
which is not present in this branch's clone. To test the simulation against
the binding CONTRACT.md API anyway, this module installs small
contract-faithful fakes for hive.content / hive.node *only when the real
modules are absent* (checked with importlib.util.find_spec, so a present
but broken real module still fails loudly). Once Slice A merges, the same
tests run against the real implementation and the fakes are never used.
The fakes live in this test file only; hive/sim.py imports the real API.
"""

import hashlib
import hmac
import importlib.util
import random
import sys
import types
import unittest
from dataclasses import dataclass, field


def _install_slice_a_fakes():
    # sys.modules first: a fake installed by an earlier import of this
    # module has no __spec__, which makes find_spec raise ValueError.
    if "hive.content" not in sys.modules and (
        importlib.util.find_spec("hive.content") is None
    ):
        content = types.ModuleType("hive.content")
        content.CHUNK_SIZE = 16384

        def content_id(data):
            return hashlib.sha256(data).hexdigest()

        def chunk_bytes(data, size=content.CHUNK_SIZE):
            return [data[i : i + size] for i in range(0, len(data), size)] or [b""]

        @dataclass
        class Chunk:
            id: str
            data: bytes

        @dataclass
        class Asset:
            path: str
            data: bytes
            id: str
            chunks: list

        def make_asset(path, data):
            chunks = [Chunk(content_id(part), part) for part in chunk_bytes(data)]
            return Asset(path=path, data=data, id=content_id(data), chunks=chunks)

        @dataclass
        class AssetMeta:
            path: str
            id: str
            size: int
            chunk_ids: list

        @dataclass
        class Manifest:
            version: int
            assets: dict
            root: str

            def to_dict(self):
                return {
                    "version": self.version,
                    "root": self.root,
                    "assets": {
                        path: {
                            "path": meta.path,
                            "id": meta.id,
                            "size": meta.size,
                            "chunk_ids": list(meta.chunk_ids),
                        }
                        for path, meta in self.assets.items()
                    },
                }

            @classmethod
            def from_dict(cls, d):
                return cls(
                    version=d["version"],
                    root=d["root"],
                    assets={
                        path: AssetMeta(**meta)
                        for path, meta in d["assets"].items()
                    },
                )

            def verify_asset(self, path, data):
                meta = self.assets.get(path)
                return meta is not None and content_id(data) == meta.id

        def build_manifest(assets, version=1):
            metas = {}
            for path, data in assets.items():
                asset = make_asset(path, data)
                metas[path] = AssetMeta(
                    path=path,
                    id=asset.id,
                    size=len(data),
                    chunk_ids=[chunk.id for chunk in asset.chunks],
                )
            joined = "".join(metas[path].id for path in sorted(metas))
            root = hashlib.sha256(joined.encode()).hexdigest()
            return Manifest(version=version, assets=metas, root=root)

        def assemble(chunk_map, meta):
            parts = []
            for chunk_id in meta.chunk_ids:
                data = chunk_map.get(chunk_id)
                if data is None or content_id(data) != chunk_id:
                    return None
                parts.append(data)
            data = b"".join(parts)
            return data if content_id(data) == meta.id else None

        content.content_id = content_id
        content.chunk_bytes = chunk_bytes
        content.Chunk = Chunk
        content.Asset = Asset
        content.make_asset = make_asset
        content.AssetMeta = AssetMeta
        content.Manifest = Manifest
        content.build_manifest = build_manifest
        content.assemble = assemble
        sys.modules["hive.content"] = content

    if "hive.node" not in sys.modules and (
        importlib.util.find_spec("hive.node") is None
    ):
        from hive.content import content_id

        node = types.ModuleType("hive.node")

        @dataclass
        class Peer:
            id: str
            latency_ms: float
            online: bool = True
            cache: dict = field(default_factory=dict)
            score: float = 1.0
            served: int = 0
            failed: int = 0
            bytes_served: int = 0

            def has(self, chunk_id):
                return chunk_id in self.cache

            def store_chunk(self, chunk_id, data):
                if content_id(data) != chunk_id:
                    return False
                self.cache[chunk_id] = data
                return True

            def get_chunk(self, chunk_id):
                return self.cache.get(chunk_id)

            def pop_challenge(self, chunk_id, nonce):
                data = self.cache.get(chunk_id)
                if data is None:
                    return None
                return hashlib.sha256(nonce + data).hexdigest()

            def record_success(self, latency_ms):
                self.served += 1
                self.score = min(2.0, self.score + 0.05)

            def record_failure(self):
                self.failed += 1
                self.score = max(0.05, self.score - 0.2)

        def verify_pop(chunk_data, nonce, response):
            expected = hashlib.sha256(nonce + chunk_data).hexdigest()
            return hmac.compare_digest(expected, response)

        def select_peer(peers, chunk_id, rng, epsilon=0.1):
            holders = [p for p in peers if p.online and p.has(chunk_id)]
            if not holders:
                return None
            if rng.random() < epsilon:
                return rng.choice(holders)
            weights = [p.score / max(p.latency_ms, 0.1) for p in holders]
            return rng.choices(holders, weights=weights, k=1)[0]

        node.Peer = Peer
        node.verify_pop = verify_pop
        node.select_peer = select_peer
        sys.modules["hive.node"] = node


_install_slice_a_fakes()

from hive.sim import SimConfig, generate_site, run_simulation  # noqa: E402

CONTRACT_KEYS = {
    "peers",
    "requests",
    "assets",
    "seed",
    "origin_requests",
    "origin_bytes",
    "peer_requests",
    "peer_bytes",
    "fulfilled",
    "requests_after_kill",
    "fulfilled_after_kill",
    "availability_after_kill",
    "hit_rate",
    "mean_latency_ms",
    "p95_latency_ms",
    "baseline_origin_bytes",
    "origin_load_reduction_pct",
    "baseline_mean_latency_ms",
}


class GenerateSiteTests(unittest.TestCase):
    def test_deterministic_per_seed(self):
        first = generate_site(random.Random(7), 5)
        second = generate_site(random.Random(7), 5)
        self.assertEqual(first, second)
        self.assertEqual(len(first), 5)
        self.assertTrue(all(len(data) > 0 for data in first.values()))

    def test_different_seed_different_site(self):
        self.assertNotEqual(
            generate_site(random.Random(7), 5),
            generate_site(random.Random(8), 5),
        )

    def test_rejects_zero_assets(self):
        with self.assertRaises(ValueError):
            generate_site(random.Random(7), 0)


class RunSimulationTests(unittest.TestCase):
    def test_exact_contract_keys(self):
        metrics = run_simulation(SimConfig(peers=10, requests=200, assets=5))
        self.assertEqual(set(metrics), CONTRACT_KEYS)

    def test_deterministic_per_seed(self):
        config = SimConfig(peers=20, requests=500, assets=10, seed=123)
        self.assertEqual(run_simulation(config), run_simulation(config))

    def test_different_seed_differs(self):
        base = run_simulation(SimConfig(peers=20, requests=500, assets=10, seed=1))
        other = run_simulation(SimConfig(peers=20, requests=500, assets=10, seed=2))
        self.assertNotEqual(base, other)

    def test_default_run_mesh_actually_serves(self):
        metrics = run_simulation(SimConfig())
        self.assertEqual(metrics["requests"], 2000)
        self.assertEqual(metrics["requests_after_kill"], 1000)
        # Peers serve real traffic and the origin is offloaded.
        self.assertGreater(metrics["peer_requests"], 0)
        self.assertGreater(metrics["peer_bytes"], 0)
        self.assertLess(metrics["origin_bytes"], metrics["baseline_origin_bytes"])
        self.assertGreater(metrics["origin_load_reduction_pct"], 90.0)
        # Site keeps serving after the origin dies.
        self.assertGreater(metrics["availability_after_kill"], 0.9)
        self.assertLessEqual(metrics["fulfilled"], metrics["requests"])
        self.assertLessEqual(
            metrics["fulfilled_after_kill"], metrics["requests_after_kill"]
        )
        # Peer/self serving beats the origin-only baseline latency.
        self.assertLess(
            metrics["mean_latency_ms"], metrics["baseline_mean_latency_ms"]
        )
        self.assertGreater(metrics["p95_latency_ms"], 0.0)
        self.assertGreaterEqual(metrics["hit_rate"], 0.0)
        self.assertLessEqual(metrics["hit_rate"], 1.0)

    def test_origin_dead_from_start_nothing_fulfilled(self):
        metrics = run_simulation(
            SimConfig(peers=10, requests=100, assets=5, origin_kill_fraction=0.0)
        )
        self.assertEqual(metrics["origin_bytes"], 0)
        self.assertEqual(metrics["fulfilled"], 0)
        self.assertEqual(metrics["requests_after_kill"], 100)
        self.assertEqual(metrics["availability_after_kill"], 0.0)
        self.assertEqual(metrics["mean_latency_ms"], 0.0)

    def test_origin_never_dies_everything_fulfilled(self):
        metrics = run_simulation(
            SimConfig(peers=10, requests=200, assets=5, origin_kill_fraction=1.0)
        )
        self.assertEqual(metrics["requests_after_kill"], 0)
        self.assertEqual(metrics["availability_after_kill"], 0.0)
        self.assertEqual(metrics["fulfilled"], 200)

    def test_total_churn_at_kill_kills_availability(self):
        metrics = run_simulation(
            SimConfig(peers=20, requests=400, assets=5, churn_fraction=1.0)
        )
        self.assertEqual(metrics["requests_after_kill"], 200)
        self.assertEqual(metrics["fulfilled_after_kill"], 0)
        self.assertEqual(metrics["availability_after_kill"], 0.0)
        # Requests before the kill still succeeded via origin/peers.
        self.assertGreater(metrics["fulfilled"], 0)

    def test_churn_reduces_or_holds_availability(self):
        calm = run_simulation(SimConfig(peers=30, requests=1000, assets=20, seed=9))
        churned = run_simulation(
            SimConfig(peers=30, requests=1000, assets=20, seed=9, churn_fraction=0.8)
        )
        self.assertLessEqual(
            churned["availability_after_kill"], calm["availability_after_kill"]
        )

    def test_zero_requests_is_safe(self):
        metrics = run_simulation(SimConfig(peers=5, requests=0, assets=3))
        self.assertEqual(metrics["fulfilled"], 0)
        self.assertEqual(metrics["baseline_origin_bytes"], 0)
        self.assertEqual(metrics["origin_load_reduction_pct"], 0.0)
        self.assertEqual(metrics["hit_rate"], 0.0)

    def test_single_peer_serves_itself_from_cache(self):
        metrics = run_simulation(
            SimConfig(peers=1, requests=100, assets=3, origin_kill_fraction=0.5)
        )
        # The lone peer caches what it fetched, so post-kill requests for
        # already-seen assets still succeed without any other peer.
        self.assertGreater(metrics["fulfilled_after_kill"], 0)
        self.assertEqual(metrics["peer_requests"], 0)

    def test_invalid_config_rejected(self):
        for kwargs in (
            {"peers": 0},
            {"requests": -1},
            {"assets": 0},
            {"origin_kill_fraction": 1.5},
            {"churn_fraction": -0.1},
            {"origin_latency_ms": -1.0},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    run_simulation(SimConfig(**kwargs))


class BenchTests(unittest.TestCase):
    """benchmarks/bench.py: scenario set and table formatting."""

    def _load_bench(self):
        import os

        path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "benchmarks",
            "bench.py",
        )
        spec = importlib.util.spec_from_file_location("hive_bench", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_scenarios_cover_10_50_200_and_churn(self):
        bench = self._load_bench()
        peer_counts = [config.peers for _, config in bench.SCENARIOS]
        self.assertEqual(peer_counts, [10, 50, 200, 50])
        self.assertGreater(bench.SCENARIOS[-1][1].churn_fraction, 0.0)

    def test_format_table_renders_rows(self):
        bench = self._load_bench()
        row = {
            "name": "peers-10",
            "peers": 10,
            "fulfilled": 2000,
            "availability_after_kill": 1.0,
            "hit_rate": 0.98,
            "origin_bytes": 123,
            "peer_bytes": 4567,
            "origin_load_reduction_pct": 99.05,
            "mean_latency_ms": 25.9,
            "p95_latency_ms": 63.8,
            "baseline_mean_latency_ms": 100.6,
        }
        table = bench.format_table([row])
        self.assertIn("not real WebRTC", table)
        self.assertIn("peers-10", table)
        self.assertIn("99.05%", table)


if __name__ == "__main__":
    unittest.main()
