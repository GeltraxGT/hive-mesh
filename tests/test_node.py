"""Slice A tests: peer cache, proof of possession, scoring, selection."""

import hashlib
import random
import unittest

from hive.content import content_id
from hive.node import SCORE_MAX, SCORE_MIN, Peer, select_peer, verify_pop

CHUNK = b"chunk-bytes-for-the-hive"
CID = content_id(CHUNK)
OTHER = b"some other chunk"
OID = content_id(OTHER)


def holder(pid="p1", latency=20.0, **kw):
    peer = Peer(id=pid, latency_ms=latency, **kw)
    assert peer.store_chunk(CID, CHUNK)
    return peer


class TestPeerStore(unittest.TestCase):
    def test_defaults(self):
        p = Peer(id="p1", latency_ms=12.5)
        self.assertTrue(p.online)
        self.assertEqual(p.cache, {})
        self.assertEqual(p.score, 1.0)
        self.assertEqual((p.served, p.failed, p.bytes_served), (0, 0, 0))

    def test_caches_are_not_shared_between_peers(self):
        a, b = Peer("a", 10.0), Peer("b", 10.0)
        a.store_chunk(CID, CHUNK)
        self.assertTrue(a.has(CID))
        self.assertFalse(b.has(CID))

    def test_store_and_get_verified_chunk(self):
        p = Peer("p1", 10.0)
        self.assertFalse(p.has(CID))
        self.assertIsNone(p.get_chunk(CID))
        self.assertTrue(p.store_chunk(CID, CHUNK))
        self.assertTrue(p.has(CID))
        self.assertEqual(p.get_chunk(CID), CHUNK)

    def test_store_rejects_mismatched_bytes(self):
        p = Peer("p1", 10.0)
        self.assertFalse(p.store_chunk(CID, OTHER))       # poisoned bytes
        self.assertFalse(p.store_chunk(OID, CHUNK))       # right bytes, wrong id
        self.assertFalse(p.store_chunk(CID, b""))
        self.assertFalse(p.has(CID))
        self.assertIsNone(p.get_chunk(CID))
        self.assertEqual(p.cache, {})

    def test_failed_store_preserves_existing_good_copy(self):
        p = holder()
        self.assertFalse(p.store_chunk(CID, b"poison"))
        self.assertEqual(p.get_chunk(CID), CHUNK)

    def test_store_idempotent(self):
        p = holder()
        self.assertTrue(p.store_chunk(CID, CHUNK))
        self.assertEqual(p.get_chunk(CID), CHUNK)

    def test_negative_latency_rejected(self):
        with self.assertRaises(ValueError):
            Peer("p1", -1.0)

    def test_initial_score_clamped_to_bounds(self):
        self.assertEqual(Peer("a", 1.0, score=99.0).score, SCORE_MAX)
        self.assertEqual(Peer("b", 1.0, score=0.0).score, SCORE_MIN)
        self.assertEqual(Peer("c", 1.0, score=-5.0).score, SCORE_MIN)


class TestProofOfPossession(unittest.TestCase):
    def test_challenge_response_is_nonce_hash(self):
        p = holder()
        nonce = b"\x01\x02\x03random-nonce"
        expected = hashlib.sha256(nonce + CHUNK).hexdigest()
        self.assertEqual(p.pop_challenge(CID, nonce), expected)
        self.assertTrue(verify_pop(CHUNK, nonce, expected))

    def test_not_held_returns_none(self):
        p = Peer("p1", 10.0)
        self.assertIsNone(p.pop_challenge(CID, b"nonce"))
        p.store_chunk(OID, OTHER)
        self.assertIsNone(p.pop_challenge(CID, b"nonce"))

    def test_wrong_nonce_fails_verification(self):
        p = holder()
        response = p.pop_challenge(CID, b"nonce-A")
        self.assertFalse(verify_pop(CHUNK, b"nonce-B", response))

    def test_response_bound_to_chunk(self):
        p = holder()
        p.store_chunk(OID, OTHER)
        nonce = b"shared-nonce"
        self.assertNotEqual(p.pop_challenge(CID, nonce),
                            p.pop_challenge(OID, nonce))
        self.assertFalse(verify_pop(OTHER, nonce, p.pop_challenge(CID, nonce)))

    def test_fresh_nonce_fresh_response_no_replay(self):
        p = holder()
        r1 = p.pop_challenge(CID, b"nonce-1")
        r2 = p.pop_challenge(CID, b"nonce-2")
        self.assertNotEqual(r1, r2)
        self.assertFalse(verify_pop(CHUNK, b"nonce-2", r1))  # replay fails

    def test_verify_rejects_garbage(self):
        nonce = b"n"
        self.assertFalse(verify_pop(CHUNK, nonce, ""))
        self.assertFalse(verify_pop(CHUNK, nonce, "0" * 64))
        self.assertFalse(verify_pop(CHUNK, nonce, None))
        self.assertFalse(verify_pop(CHUNK, nonce, b"bytes-not-str"))
        good = hashlib.sha256(nonce + CHUNK).hexdigest()
        self.assertFalse(verify_pop(CHUNK, nonce, good.upper()))


class TestScoring(unittest.TestCase):
    def test_success_raises_score_and_counts(self):
        p = Peer("p1", 20.0)
        before = p.score
        p.record_success(20.0)
        self.assertGreater(p.score, before)
        self.assertEqual(p.served, 1)
        self.assertEqual(p.failed, 0)

    def test_success_gain_matches_formula(self):
        p = Peer("p1", 50.0)
        p.record_success(50.0)  # gain = 0.1 * 50/100 = 0.05
        self.assertAlmostEqual(p.score, 1.05)
        p2 = Peer("p2", 0.0)
        p2.record_success(0.0)  # gain = 0.1
        self.assertAlmostEqual(p2.score, 1.1)

    def test_faster_success_gains_more(self):
        fast, slow = Peer("f", 5.0), Peer("s", 500.0)
        fast.record_success(5.0)
        slow.record_success(500.0)
        self.assertGreater(fast.score, slow.score)
        self.assertGreater(slow.score, 1.0)  # success never lowers

    def test_success_updates_latency_ema(self):
        p = Peer("p1", 100.0)
        p.record_success(0.0)
        self.assertAlmostEqual(p.latency_ms, 80.0)  # 0.8*100 + 0.2*0

    def test_success_tracks_bytes_served(self):
        p = Peer("p1", 10.0)
        p.record_success(10.0, bytes_served=16384)
        p.record_success(10.0)
        self.assertEqual(p.bytes_served, 16384)
        self.assertEqual(p.served, 2)

    def test_failure_lowers_score_and_counts(self):
        p = Peer("p1", 20.0)
        p.record_failure()
        self.assertAlmostEqual(p.score, 0.7)  # 1.0 * 0.7
        self.assertEqual(p.failed, 1)
        self.assertEqual(p.served, 0)

    def test_score_bounded_above(self):
        p = Peer("p1", 0.0)
        for _ in range(1000):
            p.record_success(0.0)
        self.assertEqual(p.score, SCORE_MAX)
        self.assertEqual(p.served, 1000)

    def test_score_bounded_below_but_recoverable(self):
        p = Peer("p1", 10.0)
        for _ in range(1000):
            p.record_failure()
        self.assertEqual(p.score, SCORE_MIN)
        self.assertGreater(p.score, 0.0)
        p.record_success(0.0)  # can climb back
        self.assertGreater(p.score, SCORE_MIN)

    def test_mixed_history(self):
        p = Peer("p1", 10.0)
        for _ in range(5):
            p.record_success(10.0)
        high = p.score
        p.record_failure()
        self.assertLess(p.score, high)
        self.assertEqual((p.served, p.failed), (5, 1))

    def test_negative_observed_latency_rejected(self):
        p = Peer("p1", 10.0)
        with self.assertRaises(ValueError):
            p.record_success(-1.0)
        self.assertEqual(p.served, 0)


class TestSelectPeer(unittest.TestCase):
    def test_none_when_no_peers(self):
        self.assertIsNone(select_peer([], CID, random.Random(1)))

    def test_none_when_nobody_holds(self):
        peers = [Peer("a", 5.0), Peer("b", 5.0)]
        peers[0].store_chunk(OID, OTHER)
        self.assertIsNone(select_peer(peers, CID, random.Random(1)))

    def test_offline_holders_never_selected(self):
        offline = holder("off", 1.0, online=False)
        self.assertIsNone(select_peer([offline], CID, random.Random(1)))
        online = holder("on", 999.0)  # much slower, but reachable
        for seed in range(20):
            picked = select_peer([offline, online], CID, random.Random(seed),
                                 epsilon=0.5)
            self.assertIs(picked, online)

    def test_non_holders_never_selected(self):
        empty = Peer("empty", 1.0, score=SCORE_MAX)
        real = holder("real", 999.0, score=SCORE_MIN)
        for seed in range(20):
            picked = select_peer([empty, real], CID, random.Random(seed),
                                 epsilon=0.5)
            self.assertIs(picked, real)

    def test_single_candidate(self):
        only = holder()
        self.assertIs(select_peer([only], CID, random.Random(3)), only)

    def test_deterministic_given_rng(self):
        peers = [holder(f"p{i}", latency=10.0 * (i + 1)) for i in range(5)]
        for epsilon in (0.0, 0.1, 1.0):
            rng = random.Random(42)
            seq_a = [select_peer(peers, CID, rng, epsilon=epsilon).id
                     for _ in range(50)]
            rng = random.Random(42)
            seq_b = [select_peer(peers, CID, rng, epsilon=epsilon).id
                     for _ in range(50)]
            self.assertEqual(seq_a, seq_b)

    def test_weighted_choice_favours_fast_high_score(self):
        fast = holder("fast", 5.0, score=2.0)
        slow = holder("slow", 500.0, score=0.05)
        rng = random.Random(7)
        picks = [select_peer([fast, slow], CID, rng, epsilon=0.0).id
                 for _ in range(500)]
        self.assertGreater(picks.count("fast"), 490)

    def test_epsilon_exploration_reaches_weak_peer(self):
        strong = holder("strong", 5.0, score=2.0)
        weak = holder("weak", 500.0, score=0.05)
        rng = random.Random(7)
        picks = [select_peer([strong, weak], CID, rng, epsilon=1.0).id
                 for _ in range(200)]
        # Pure exploration is uniform: both get picked often.
        self.assertGreater(picks.count("weak"), 50)
        self.assertGreater(picks.count("strong"), 50)

    def test_zero_latency_peer_selectable(self):
        instant = holder("instant", 0.0)
        other = holder("other", 50.0)
        rng = random.Random(1)
        picks = {select_peer([instant, other], CID, rng, epsilon=0.0).id
                 for _ in range(50)}
        self.assertIn("instant", picks)

    def test_invalid_epsilon(self):
        peers = [holder("a"), holder("b")]
        for bad in (-0.1, 1.1):
            with self.assertRaises(ValueError):
                select_peer(peers, CID, random.Random(1), epsilon=bad)


if __name__ == "__main__":
    unittest.main()
