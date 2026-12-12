# Hive Mesh Protocol Specification

```
Network Working Group                                          Hive Mesh
Request for Comments: HM-0001                              December 2026
Category: Experimental

        Hive Mesh: Visitor-Relayed Content-Addressed Asset Delivery
```

## Status of This Memo

This memo defines an experimental protocol for peer-assisted delivery of
static web assets. It does not specify an Internet standard of any kind.
Distribution of this memo is unlimited.

**Honest labelling.** The reference implementation accompanying this
specification is a *simulation*: programmatic peers executing the real
protocol rules defined here. It is not a real WebRTC deployment, it does
not traverse NATs, and it does not move bytes between real browsers. See
Section 11 (Honest Limits) before drawing conclusions from any benchmark
or demo produced by the reference implementation.

## Abstract

Hive Mesh lets the visitors of a website relay that website to each
other. Every asset of a site is split into fixed-size chunks, and every
chunk is named by the SHA-256 hash of its contents (content addressing).
A signed-or-trusted manifest lists each asset, its chunks, and a
Merkle-style root hash over the whole site. A visitor who downloads an
asset keeps its chunks in a local cache and can serve them to later
visitors. Because a chunk's name is its hash, any recipient can verify
any chunk from any source, trusted or not. Proof-of-possession
challenges audit peers that claim to hold chunks, and a peer score
routes requests toward peers that answer quickly and reliably. When the
origin server dies, the site keeps serving from whatever chunks the
mesh collectively holds. Content addressing defeats poisoning outright;
free-riding, Sybil, and eclipse attacks are mitigated or discussed but
not solved, and peers necessarily learn which chunks are requested.

## Table of Contents

1. Introduction
2. Terminology
3. Content Addressing
4. Manifest and Merkle Root
5. Chunk Exchange
6. Proof of Possession
7. Peer Scoring
8. Origin-Death Behaviour
9. Abuse Model
10. Security Considerations
11. Honest Limits
12. Reference Implementation Mapping

## 1. Introduction

A static website normally has a single point of failure and a single
point of cost: the origin server. Every visitor downloads the same
HTML, CSS, JavaScript, fonts, and images from the same place, and if
that place goes away — hosting bill unpaid, server down, domain seized,
author unreachable — the site is gone even though thousands of browsers
may still hold perfect copies of every byte in their caches.

Hive Mesh turns those caches into the distribution network:

- Assets are split into content-addressed chunks (Section 3).
- A manifest describes the whole site and is anchored by one root hash
  (Section 4).
- Visitors fetch chunks from other visitors when possible and from the
  origin only when necessary, then cache what they fetched and serve it
  onward (Section 5).
- Peers that claim to hold chunks can be audited with
  proof-of-possession challenges (Section 6), and a reputation score
  steers traffic toward good peers (Section 7).
- If the origin dies, service continues from the mesh for as long as
  the needed chunks survive somewhere in it (Section 8).

The design deliberately trades freshness and control for survivability.
It suits static, public, cacheable content: documentation, portfolios,
archives, campaign pages, mirrors of material at risk of disappearing.
It does not suit personalised, dynamic, or access-controlled content,
and Section 9.5 explains why requested-chunk privacy is weak by
construction.

## 2. Terminology

The key words "MUST", "MUST NOT", "REQUIRED", "SHALL", "SHALL NOT",
"SHOULD", "SHOULD NOT", "RECOMMENDED", "MAY", and "OPTIONAL" in this
document are to be interpreted as described in RFC 2119.

- **Origin**: the authoritative server for a site. The origin publishes
  the manifest and holds every chunk. It is the fallback of last resort,
  not the default path.
- **Peer**: a visitor's client participating in the mesh. A peer is
  simultaneously a downloader (of chunks it wants), a cache (of chunks
  it holds), and a server (of chunks it offers to others).
- **Asset**: one file of the site, identified by its path (for example
  `index.html` or `assets/hero.webp`) and by the hash of its full
  contents.
- **Chunk**: a fixed-size slice of an asset. The unit of exchange,
  caching, and verification.
- **Content ID**: the SHA-256 hex digest of a byte string. Used both
  for chunks and for whole assets.
- **Manifest**: the document listing every asset, its size, its content
  ID, and the ordered content IDs of its chunks, plus a root hash over
  all assets.
- **Holder**: a peer whose cache contains a given chunk.
- **Advertisement**: a peer's claim, explicit or implied, that it holds
  a chunk. Advertisements are untrusted until audited or redeemed.
- **Proof of possession (PoP)**: a challenge-response exchange by which
  a peer demonstrates that it actually holds a chunk it advertises
  (Section 6).
- **Score**: a peer's locally-observed reputation value used to route
  requests (Section 7). Scores are opinions held by observers, not
  global facts.
- **Availability**: the fraction of requests fulfilled. *Availability
  after kill* is that fraction measured only over requests issued after
  the origin's death.
- **Hit rate**: the fraction of fulfilled chunk fetches served by peers
  rather than by the origin.
- **Origin load saved**: one minus the ratio of bytes actually served
  by the origin to the bytes the origin would have served with no mesh
  (the baseline), expressed as a percentage.

## 3. Content Addressing

### 3.1 Chunking

An asset's bytes are split into consecutive chunks of
`CHUNK_SIZE = 16384` bytes (16 KiB). The final chunk holds the
remainder and MAY be shorter; an asset whose size is an exact multiple
of the chunk size has no trailing empty chunk. An empty asset has zero
chunks. Chunk boundaries depend only on the asset bytes, so every peer
chunks identically without coordination.

16 KiB is a compromise: small enough that a popular asset spreads over
many peers and a failed transfer wastes little, large enough that
per-chunk overhead (a 64-character hex ID, request framing, hash
verification) stays negligible.

### 3.2 Content IDs

The content ID of any byte string `data` is:

```
content_id(data) = hex( SHA-256(data) )
```

lowercase hex, 64 characters. A chunk's ID is the content ID of the
chunk bytes; an asset's ID is the content ID of the whole asset bytes.

This single rule is the foundation of the protocol's integrity story:

- A chunk is *self-verifying*. Whoever receives bytes claiming to be
  chunk `X` computes `content_id(bytes)` and accepts them if and only
  if the result equals `X`. The source's identity, honesty, and
  transport security are irrelevant to correctness.
- Identical chunks deduplicate for free, within an asset, across
  assets, and across sites using the same chunking.
- A peer MUST NOT store or serve bytes under an ID they do not hash to,
  and MUST verify before storing, so a poisoned chunk can never enter
  an honest cache (see Section 9.2).

SHA-256 collision resistance is assumed. If it falls, content
addressing falls with it; the manifest version field (Section 4.1)
exists partly to allow a future hash migration.

## 4. Manifest and Merkle Root

### 4.1 Structure

A manifest is a JSON-compatible object:

```
{
  "version": 1,
  "assets": {
    "index.html": {
      "path": "index.html",
      "id": "<sha256 of asset bytes>",
      "size": 51234,
      "chunk_ids": ["<sha256>", "<sha256>", ...]
    },
    ...
  },
  "root": "<sha256>"
}
```

`chunk_ids` are in asset order; reassembling an asset is concatenating
the chunk bytes in that order. `size` is the asset length in bytes and
lets a downloader sanity-check the chunk count
(`ceil(size / CHUNK_SIZE)`, zero for an empty asset) before fetching.

### 4.2 Merkle root construction

The root is a Merkle-style hash over the sorted asset IDs:

1. Collect the asset IDs (`id` of every asset), sort them
   lexicographically as hex strings. These are the leaves. Sorting by
   ID (not path) makes the root independent of path naming and of
   manifest serialisation order.
2. While more than one value remains, pair adjacent values
   `(left, right)` and replace each pair with
   `hex( SHA-256( bytes.fromhex(left) || bytes.fromhex(right) ) )`.
   If the count is odd, the final unpaired value is duplicated and
   paired with itself. Leaves are a sorted multiset: identical content
   at two paths contributes two leaves.
3. The single remaining value is the root. A one-asset site's root is
   that asset's ID. An empty site's root is `content_id(b"")`, the
   SHA-256 of the empty string.

The root commits to the exact multiset of asset contents. Two manifests
with the same root describe byte-identical sites (up to hash
collisions), so the root is the one value a visitor needs from a
trusted channel — a bookmark, a printed QR code, a signed post — to
verify everything else the mesh hands them. A manifest whose recomputed
root does not match its stated root MUST be rejected.

Note what the root does *not* commit to: paths. Renaming an asset does
not change the root. Deployments that care about path integrity SHOULD
sign the full manifest or include paths in the leaf hash in a future
version; the reference implementation follows the construction above.

### 4.3 Assembly and verification

Given a chunk map and an asset's metadata, assembly succeeds only if
*all* of the following hold, and returns nothing otherwise:

1. every ID in `chunk_ids` is present in the map;
2. each chunk's bytes hash to the ID they were stored under;
3. the concatenated bytes hash to the asset `id`.

Rule 3 is redundant given rules 1–2 and an honest manifest, and that is
the point: it also catches a dishonest or corrupted manifest whose
chunk list does not actually compose the claimed asset. Verification is
all-or-nothing; a partially verified asset MUST NOT be rendered.

### 4.4 Manifest distribution and trust

The manifest is small (one entry per asset, one ID per chunk) and MAY
be fetched from the origin, from a peer, or from any mirror, *provided*
its root is checked against a trusted value or the manifest itself is
signed by the site operator. Without one of those anchors, a malicious
manifest simply describes a different site, and content addressing
faithfully verifies the wrong content. Hive Mesh moves trust from
"every byte, every time" to "one root hash, once"; it does not
eliminate trust.

## 5. Chunk Exchange

### 5.1 Request flow

To obtain an asset, a peer:

1. Looks up the asset in the manifest and determines which chunk IDs it
   already holds. Held chunks are used directly; only missing chunks
   are fetched.
2. For each missing chunk, selects a source (Section 5.2): a holder
   peer if one is known and online, otherwise the origin if it is
   alive, otherwise the fetch fails.
3. Requests the chunk, and on receipt verifies
   `content_id(bytes) == chunk_id` before storing it. Bytes that fail
   verification MUST be discarded, MUST NOT be cached or relayed, and
   the serving peer's score MUST be penalised as a failure
   (Section 7).
4. Caches verified chunks and thereafter advertises and serves them.
   This is the relay step that makes the mesh grow: every download
   creates a new source.
5. Assembles and verifies the asset per Section 4.3 before use.

Requests for different chunks of one asset MAY proceed in parallel and
from different peers; chunk independence is what makes that safe.

### 5.2 Source selection

Among online holders of a chunk, selection is score/latency-weighted
with epsilon exploration:

- With probability `epsilon` (reference value 0.1), choose uniformly at
  random among online holders. Exploration keeps new and recovering
  peers discoverable and prevents early winners from locking in all
  traffic forever.
- Otherwise choose with probability proportional to
  `score / (latency_ms + 5)`, favouring peers that have proven reliable and
  are quick to answer.

Selection MUST consider only peers that are online and advertise the
chunk. If no holder is available, the origin is the fallback while it
lives. Selection is a local decision: two peers with different score
tables will route differently, and that is acceptable — scores are
observations, not consensus.

### 5.3 Latency model

The reference simulation models a chunk fetch as the source's base
latency plus a transfer term proportional to chunk size; the origin's
base latency (reference default 80 ms) is typically higher than a
nearby peer's, which is where the mesh's latency win comes from.
Deployments on real transports would measure rather than model this.
The model is stated here so benchmark numbers can be interpreted: they
show the effect of the routing rules under stated assumptions, not
measured Internet performance.

### 5.4 Caching and eviction

A peer SHOULD cache every verified chunk it fetches, subject to a
storage budget. When the budget is exceeded, eviction policy is local;
least-recently-used is RECOMMENDED, with a preference for retaining
chunks that are rare in the mesh (few known holders), since popular
chunks are cheap to refetch and rare chunks are the ones whose loss
kills availability after origin death (Section 8.2). A peer that
evicts a chunk MUST stop advertising it; advertising chunks no longer
held is exactly what proof of possession catches (Section 6).

### 5.5 Churn

Peers join and leave without ceremony. A peer that goes offline simply
stops answering; requesters observe timeouts, record failures, and
retry other holders or the origin. No departure protocol is required
for correctness, though a graceful peer MAY announce its departure so
neighbours stop routing to it sooner. Churn is the normal state of a
browser mesh — tabs close — and every mechanism in this specification
is designed to degrade gracefully under it rather than assume stability.

## 6. Proof of Possession

### 6.1 Challenge and response

An auditor who wants to check that peer P really holds chunk `X` sends
a fresh random nonce. P responds with:

```
response = hex( SHA-256( nonce || chunk_bytes ) )
```

or declines (returns nothing) if it does not hold the chunk. The
auditor verifies by computing the same value from its own copy of the
chunk bytes and comparing in constant time.

The nonce MUST be unpredictable and single-use; otherwise P could
replay a recorded response or precompute answers for chunks it does not
hold. The response binds the chunk bytes to this specific challenge, so
producing it requires having the bytes at challenge time (or a live
accomplice who does — see Section 6.3).

### 6.2 Who can verify, and who needs to

Verification requires knowing the chunk bytes, so the set of possible
auditors is: the origin (which holds everything), and any peer that
itself holds the chunk. In practice:

- The **origin** spot-checks peers' advertisements to build an honest
  picture of replication and to prune liars from any directory it
  maintains.
- **Peers** audit each other before trusting advertisements for routing
  or for rare-chunk retention decisions.
- **Downloaders do not need PoP for integrity at all.** A downloader
  verifies the received chunk's hash against the manifest regardless of
  who served it (Sections 3.2, 5.1). PoP exists to audit *claims* —
  to know whether the mesh's advertised replication is real before
  relying on it, especially before the origin dies — not to make
  transfers trustworthy. Transfers already are.

### 6.3 Limits of the proof

PoP proves possession at challenge time, nothing more:

- It does not prove the peer will serve the chunk later, serve it
  quickly, or still hold it tomorrow. Scores (Section 7) track
  behaviour over time; PoP is a snapshot.
- A peer can relay the challenge to an accomplice who holds the chunk
  and forward the response. PoP therefore proves "this peer can obtain
  the chunk promptly", which is weaker than "these bytes are in this
  peer's cache". Tight response deadlines raise the cost of relaying
  but cannot eliminate it.
- Repeated challenges leak nothing about the chunk beyond what holding
  it already reveals, since responses are hashes of nonce-prefixed
  bytes; but challenge *patterns* reveal which chunks the auditor cares
  about.

A failed or declined challenge SHOULD lower the peer's score and MUST
cause the auditor to disregard that peer's advertisement of that chunk
until it is re-proven.

## 7. Peer Scoring

Each peer maintains a score for each other peer it interacts with. The
score is a bounded reputation value:

- Scores start at 1.0 and are bounded to [0.05, 2.0]. The floor keeps a
  peer recoverable (it can still be explored, Section 5.2); the ceiling
  keeps any single peer from dominating routing.
- On a successful, verified chunk delivery, the score increases, with
  a larger increase for lower observed latency:
  `score = min(2.0, score + 0.1 * 50 / (50 + latency_ms))`.
- On a failure — timeout, refusal, disconnect mid-transfer, or bytes
  that fail hash verification — the score decreases multiplicatively:
  `score = max(0.05, score * 0.7)`. Multiplicative decay means repeated
  failures sink a peer quickly, while a single failure after a long
  good history is survivable.

Exact constants are a local tuning matter; the invariants are not:
success MUST raise the score, failure MUST lower it, and the score MUST
stay bounded. Selection weight is `score / (latency_ms + 5)` (Section 5.2),
so score and speed jointly decide routing.

Scores are deliberately *not* gossiped as facts. A score is one peer's
opinion from its own observations; accepting others' scores at face
value would let a Sybil cluster bad-mouth honest peers and praise
itself (Section 9.3). A deployment MAY share coarse hints ("this peer
answered me recently") but MUST weight its own observations above
reported ones.

## 8. Origin-Death Behaviour

### 8.1 What happens when the origin dies

Origin death is not an event the protocol can reliably detect — a dead
origin, a slow origin, and a partitioned network look alike — and the
protocol does not need to detect it. Behaviour is the same either way:
requests go to holder peers first (Section 5.2), fall back to the
origin, and fail only when no holder answers and the origin does not
either. When the origin dies, the fallback simply stops succeeding,
and the mesh carries whatever load its collective cache covers.

Concretely, after origin death:

- Assets whose every chunk is held by at least one reachable online
  peer continue to serve in full, verified exactly as before. Integrity
  does not depend on the origin and does not degrade.
- Assets missing even one chunk from the reachable mesh fail to
  assemble (Section 4.3) and MUST NOT be served partially. Availability
  is therefore a property of *replication completeness*, not of raw
  peer count: one missing 16 KiB chunk kills a whole asset.
- No new content can enter the mesh. The site is frozen at the last
  manifest the mesh collectively holds. Updates, corrections, and
  takedowns are impossible until an origin (or a new trusted manifest
  channel) returns.
- Peers that join after the death can still bootstrap from other peers
  if they obtain the manifest and root through some channel
  (Section 4.4), and they strengthen the mesh by caching what they
  fetch.

### 8.2 Availability depends on replication

Availability after kill is determined before the kill, by how
completely and redundantly the mesh replicated the site while the
origin lived. Popular assets replicate themselves through ordinary
demand. Unpopular assets — the long tail of old pages and rare images —
may exist only on the origin and a handful of peers, and churn
(Section 5.5) erodes them further. Deployments that care about
survival SHOULD therefore:

- encourage or perform background replication of under-replicated
  chunks while the origin is alive, using PoP audits (Section 6) to
  measure true replication rather than advertised replication;
- retain rare chunks preferentially under eviction pressure
  (Section 5.4);
- treat "every chunk held by at least *k* independent peers" as the
  health metric, for a *k* chosen against expected churn.

The reference simulation measures exactly this: it kills the origin
partway through a request stream (optionally taking a fraction of
peers offline at the same moment, modelling correlated churn) and
reports availability after kill separately from overall availability.

### 8.3 Resurrection

If the origin returns, nothing special happens: it resumes answering
fallback requests, publishes a new manifest version if the site
changed, and peers converge to the new root as they fetch it. Chunks
from the old version remain valid content-addressed objects and are
harmless to keep; they simply stop being referenced.

## 9. Abuse Model

### 9.1 Free-riding

A free-rider downloads chunks and never serves any: it keeps no cache,
answers no requests, or leaves immediately after loading the page.
Free-riding cannot be prevented in a voluntary browser mesh — a tab
can always close — but it can be made less profitable and less harmful:

- Scores already route around peers that never succeed at serving;
  a pure free-rider simply never earns traffic or standing.
- A deployment MAY apply tit-for-tat: prioritise serving peers that
  have served you, and deprioritise (not refuse) peers with no serving
  history. Refusal is NOT RECOMMENDED; it punishes new visitors, who
  are indistinguishable from free-riders until they have had a chance
  to relay.
- The system's real defence is arithmetic: serving a cached chunk
  costs a peer almost nothing, so even a minority of relaying peers
  can carry the mesh, as the reference benchmarks illustrate.

Free-riding degrades capacity; it never corrupts content.

### 9.2 Poisoning

Poisoning — serving wrong bytes for a chunk — is **defeated by content
addressing**, not merely mitigated. Bytes that do not hash to the
requested ID are discarded on receipt (Section 5.1), never cached,
never relayed, and the attempt costs the poisoner score. There is no
way to make a victim accept, store, or forward corrupted content
without breaking SHA-256. The worst a poisoner achieves is wasting one
request slot, after which routing avoids it. The same argument covers
a compromised or impersonated origin serving tampered assets: without a
manifest whose root the victim trusts, tampered bytes fail assembly
verification (Section 4.3).

### 9.3 Sybil attacks

A Sybil attacker mints many fake peer identities to gain influence:
dominating holder lists, praising itself, or surrounding a victim. Hive
Mesh has no identity system — peer IDs are cheap — so Sybil resistance
is **discussed, not solved**:

- Because scores are local opinions (Section 7), Sybil praise of Sybils
  does not directly poison an honest peer's routing table; the attacker
  must actually serve chunks well to earn score from each observer.
- Content addressing caps the damage: Sybils cannot corrupt content
  (Section 9.2), only withhold it, waste request slots, or observe
  requests (Section 9.5).
- Deployments needing stronger resistance must import it from outside:
  proof-of-work or rate-limited admission, identity anchored in an
  account system, or diversity rules that cap how many holders from one
  network neighbourhood are trusted for a rare chunk. Each costs the
  openness that makes a visitor mesh attractive, so the reference
  design does not impose one.

### 9.4 Eclipse attacks

An eclipse attacker controls all of a victim's connections, so the
victim sees only attacker-chosen peers and advertisements. Combined
with Sybil identities, this lets the attacker censor chunks (claim
nobody holds them), funnel the victim's requests for observation, or
feed it a stale manifest. Content addressing still prevents forgery —
the victim gets genuine bytes or nothing — but censorship and
observation remain possible. Mitigations are the standard ones and are
likewise partial: maintain connections to diverse peers, keep at least
one path to the origin or a known-good directory while available, and
treat "chunk unavailable everywhere" claims with suspicion when the
manifest says the chunk exists. A full eclipse defence is out of scope
for this specification.

### 9.5 Privacy

Peers see requested chunks. This is inherent to the design and MUST be
disclosed to users, not buried:

- A serving peer learns which chunk IDs a requester wants, and chunk
  IDs map through the public manifest to specific assets. Requesting a
  site's assets from its visitors therefore reveals, to those visitors,
  that you are viewing that site and which parts of it.
- The origin, conversely, sees *less* than in the conventional model:
  only fallback requests and manifest fetches reach it.
- Requesters also expose network addresses to the peers they connect
  to, as in any peer-to-peer system.

Partial mitigations exist — fetching chunks from several peers so no
single peer sees the full asset list, padding requests with decoy
chunk fetches, or routing through relays — but each costs bandwidth or
latency, and none makes a public-content mesh private in the way an
anonymity network is. Hive Mesh is for public content whose readership
is not secret. Do not deploy it for content where the act of reading is
sensitive.

### 9.6 Other abuse

- **Cache pollution**: advertising or pushing useless chunks to waste
  peers' storage. Peers only cache chunks they fetched for assets in a
  manifest they trust (Section 5.4), so pollution is bounded by the
  site's own size.
- **Amplification / request flooding**: a peer can ask many holders for
  the same chunk. Serving is cheap and idempotent; peers SHOULD rate
  limit per requester and MAY ignore requesters whose score with them
  is at the floor.
- **Selective withholding**: holding a rare chunk and refusing to serve
  it to extort or censor. Replication (Section 8.2) is the answer; a
  chunk held by *k* independent peers cannot be withheld by one.

## 10. Security Considerations

- **Integrity** rests on SHA-256 and on the manifest root reaching the
  visitor over a trusted channel (Section 4.4). Everything else —
  chunks, advertisements, scores — is verified or treated as opinion.
- **Confidentiality** is not provided for content (it is public by
  assumption) and is weak for reading patterns (Section 9.5).
  Transport encryption between peers, where the transport offers it,
  protects against passive network observers but not against the peers
  themselves.
- **Availability** is probabilistic and replication-dependent
  (Section 8.2); the protocol provides no guarantee that any given
  chunk survives.
- **Nonce handling** for PoP (Section 6.1) requires a cryptographically
  secure random source and single-use nonces; predictable nonces void
  the proof.
- **Constant-time comparison** MUST be used when verifying PoP
  responses, to avoid leaking the expected value byte by byte through
  timing.
- **Resource exhaustion**: peers MUST bound cache size, concurrent
  requests served, and per-requester rate. A mesh that can be made to
  burn a visitor's battery or bandwidth will be switched off, and a
  switched-off mesh serves nothing.
- **Manifest freshness**: a peer holding an old manifest serves an old
  site, correctly verified and quietly stale. Version numbers and root
  gossip mitigate this while any trusted channel lives; after origin
  death, staleness is the price of survival (Section 8.1).

## 11. Honest Limits

What this specification describes and what the reference implementation
does are related but not identical. The limits, stated plainly:

- **Simulation, not deployment.** The reference implementation's peers
  are programmatic objects in one process (and, in the web demo,
  simulated nodes on a canvas). The protocol rules — content
  addressing, manifest verification, source selection, scoring, PoP —
  are the real rules from this document, executed for real. The
  *transport* is not real.
- **No real WebRTC.** There is no browser-to-browser data channel, no
  signaling server, no ICE, no STUN/TURN, and therefore **no NAT
  traversal**. Real browsers behind NATs cannot simply connect to each
  other; a production deployment needs signaling infrastructure and
  relay fallback, whose cost and centralisation partially offset the
  mesh's benefits. Nothing in the simulation measures those costs.
- **Modelled latency and churn.** Benchmark latencies come from the
  stated model (Section 5.3), and churn is a parameter, not an
  observation of real visitor behaviour. Numbers show what the rules
  produce under the assumptions; they are not measurements of the
  Internet.
- **No persistence story.** Real browser caches are evictable,
  quota-limited, and cleared by users. The simulation's caches persist
  exactly as long as the model says they do.
- **Unsolved abuse.** Sybil and eclipse attacks are analysed, not
  solved (Sections 9.3, 9.4). Privacy of reading patterns is weak by
  construction (Section 9.5). Free-riding is tolerated, not prevented
  (Section 9.1).
- **Frozen after death.** Origin death preserves the site as it was;
  it does not preserve the ability to update it (Section 8.1).

The claim the project does make is narrow and checkable: under the
stated model, content-addressed visitor relaying with score-based
routing offloads most origin traffic while the origin lives, and keeps
serving after it dies, with integrity verified end to end. The
simulation exists to test that claim, and its code and parameters are
open to inspection.

## 12. Reference Implementation Mapping

| Specification concept | Reference implementation |
|---|---|
| Chunk size, content IDs, chunking (Section 3) | `hive/content.py`: `CHUNK_SIZE`, `content_id`, `chunk_bytes`, `Chunk` |
| Assets, manifest, Merkle root, assembly (Section 4) | `hive/content.py`: `Asset`, `make_asset`, `AssetMeta`, `Manifest`, `build_manifest`, `assemble` |
| Peers, caches, verified storage (Section 5) | `hive/node.py`: `Peer.has`, `Peer.store_chunk`, `Peer.get_chunk` |
| Source selection (Section 5.2) | `hive/node.py`: `select_peer` (epsilon exploration, score/latency weight) |
| Proof of possession (Section 6) | `hive/node.py`: `Peer.pop_challenge`, `verify_pop` |
| Peer scoring (Section 7) | `hive/node.py`: `Peer.record_success`, `Peer.record_failure` |
| Simulation, origin kill, churn, metrics (Sections 5.3, 8) | `hive/sim.py`: `SimConfig`, `generate_site`, `run_simulation` |
| Command-line interface | `hive/cli.py`, `hive/__main__.py`, `bin/hive` |
| Benchmarks | `benchmarks/bench.py` |
| Interactive demo (simulated mesh, kill-origin) | `web/index.html`, `web/hive.css`, `web/hive.js` |

Where this document and the code disagree, the code is what ran and
this document is what was intended; discrepancies are bugs in one of
them and should be reported as such.

## References

- RFC 2119 — Key words for use in RFCs to Indicate Requirement Levels.
- FIPS 180-4 — Secure Hash Standard (SHA-256).

*End of memo.*
