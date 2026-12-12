"""Peers for Hive Mesh (simulation — programmatic peers, real protocol
rules; not real WebRTC).

A peer caches content-addressed chunks and serves them to other
visitors. Three protocol rules live here:

* **Verified storage** — a peer only stores bytes whose hash matches the
  chunk id they claim to be, so a cache can never (knowingly) hold
  poisoned content under a good id.
* **Proof of possession (PoP)** — a challenger sends a random ``nonce``
  for a chunk id; a peer that really holds the chunk answers
  ``sha256(nonce + chunk_data)``. Who can verify that answer? Only
  someone who already holds the chunk bytes (another holder, or the
  origin spot-checking peers that claim to cache its assets): they
  recompute the digest from their own copy. A downloader who does not
  yet hold the chunk cannot check a PoP response — and does not need
  to: whatever bytes it finally downloads are verified by hashing them
  against the chunk id in the manifest, which defeats poisoning
  regardless of what any peer claimed. PoP audits *claims* (scoring,
  free-rider detection); content addressing guarantees *bytes*.
* **Peer scoring + selection** — successes raise a peer's score,
  failures lower it, and selection is score/latency-weighted with
  epsilon exploration so new or recovered peers still get chances.

Score formula (exact)
---------------------
Scores are bounded to ``[SCORE_MIN, SCORE_MAX] = [0.05, 2.0]`` and start
at 1.0. The floor is deliberately non-zero so a peer can always recover
through exploration; the ceiling stops one fast peer from monopolising
selection.

* ``record_success(latency_ms)``: ``served += 1``;
  ``score = min(2.0, score + 0.1 * 50 / (50 + latency_ms))`` — a fast
  serve gains up to +0.1, a 50 ms serve +0.05, a slow serve almost
  nothing, and a success never lowers the score. The observed latency
  is also folded into ``latency_ms`` as an exponential moving average
  (``latency_ms = 0.8 * latency_ms + 0.2 * observed``) so selection
  tracks current behaviour rather than the peer's initial estimate.
* ``record_failure()``: ``failed += 1``;
  ``score = max(0.05, score * 0.7)`` — multiplicative decay, so repeated
  failures sink a peer quickly toward (but never below) the floor.

Selection (exact)
-----------------
``select_peer`` considers only peers that are online *and* hold the
chunk. With probability ``epsilon`` it explores: a uniform random choice
among those candidates. Otherwise it exploits: a weighted random choice
with weight ``score / (latency_ms + 5.0)`` per candidate (the +5 ms
term keeps a 0 ms peer's weight finite). Candidates keep their input
order and all randomness comes from the caller's ``random.Random``, so
selection is deterministic for a given seed and peer list.
"""

from __future__ import annotations

import hashlib
import hmac
import random
from dataclasses import dataclass, field

from hive.content import content_id

__all__ = ["Peer", "verify_pop", "select_peer", "SCORE_MIN", "SCORE_MAX"]

SCORE_MIN = 0.05
SCORE_MAX = 2.0


@dataclass
class Peer:
    """One visitor's browser cache, as a programmatic peer."""

    id: str
    latency_ms: float
    online: bool = True
    cache: dict[str, bytes] = field(default_factory=dict)
    score: float = 1.0
    served: int = 0
    failed: int = 0
    bytes_served: int = 0

    def __post_init__(self) -> None:
        if self.latency_ms < 0:
            raise ValueError(f"latency_ms must be >= 0, got {self.latency_ms!r}")
        self.score = min(SCORE_MAX, max(SCORE_MIN, self.score))

    def has(self, chunk_id: str) -> bool:
        """True iff this peer's cache holds ``chunk_id``."""
        return chunk_id in self.cache

    def store_chunk(self, chunk_id: str, data: bytes) -> bool:
        """Store ``data`` under ``chunk_id`` only if it verifies.

        Returns True and stores iff ``content_id(data) == chunk_id``;
        on mismatch returns False and stores nothing (an existing good
        copy under that id is left untouched).
        """
        data = bytes(data)
        if content_id(data) != chunk_id:
            return False
        self.cache[chunk_id] = data
        return True

    def get_chunk(self, chunk_id: str) -> bytes | None:
        """Return the cached bytes for ``chunk_id``, or None if absent.

        This is a pure cache lookup: whether an offline peer can be
        reached at all is the caller's concern (``select_peer`` already
        filters offline peers out).
        """
        return self.cache.get(chunk_id)

    def pop_challenge(self, chunk_id: str, nonce: bytes) -> str | None:
        """Answer a proof-of-possession challenge for ``chunk_id``.

        Returns ``sha256(nonce + chunk_data).hexdigest()`` if the chunk
        is held, else None. The nonce must be fresh/random per challenge
        or a peer could replay a recorded answer without holding bytes.
        """
        data = self.cache.get(chunk_id)
        if data is None:
            return None
        return hashlib.sha256(bytes(nonce) + data).hexdigest()

    def record_success(self, latency_ms: float, bytes_served: int = 0) -> None:
        """Record a successful serve at the observed latency.

        See the module docstring for the exact score formula.
        ``bytes_served`` is optional bookkeeping for callers that track
        transfer volume; it does not affect the score.
        """
        if latency_ms < 0:
            raise ValueError(f"latency_ms must be >= 0, got {latency_ms!r}")
        self.served += 1
        self.bytes_served += bytes_served
        gain = 0.1 * 50.0 / (50.0 + latency_ms)
        self.score = min(SCORE_MAX, self.score + gain)
        self.latency_ms = 0.8 * self.latency_ms + 0.2 * latency_ms

    def record_failure(self) -> None:
        """Record a failed serve (timeout, disconnect, bad bytes)."""
        self.failed += 1
        self.score = max(SCORE_MIN, self.score * 0.7)


def verify_pop(chunk_data: bytes, nonce: bytes, response: str) -> bool:
    """Verify a PoP ``response`` against a known copy of the chunk.

    Only a holder of the chunk (or the origin) can run this check — see
    the module docstring. Comparison is constant-time so the response
    cannot be probed byte by byte through timing.
    """
    if not isinstance(response, str):
        return False
    expected = hashlib.sha256(bytes(nonce) + bytes(chunk_data)).hexdigest()
    return hmac.compare_digest(expected, response)


def select_peer(
    peers,
    chunk_id: str,
    rng: random.Random,
    epsilon: float = 0.1,
) -> Peer | None:
    """Pick an online holder of ``chunk_id`` to fetch from, or None.

    Score/latency-weighted choice with epsilon exploration; see the
    module docstring for the exact rule. Deterministic given ``rng``.
    """
    if not 0.0 <= epsilon <= 1.0:
        raise ValueError(f"epsilon must be in [0, 1], got {epsilon!r}")
    if rng is None:
        rng = random.Random()
    candidates = [p for p in peers if p.online and p.has(chunk_id)]
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]
    if rng.random() < epsilon:
        return rng.choice(candidates)
    weights = [p.score / (p.latency_ms + 5.0) for p in candidates]
    pick = rng.random() * sum(weights)
    cumulative = 0.0
    for peer, weight in zip(candidates, weights):
        cumulative += weight
        if pick < cumulative:
            return peer
    return candidates[-1]  # float rounding at the very top edge
