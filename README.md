# Hive Mesh

**Visitors relay for each other.** A browser-to-browser mesh protocol
simulation: peers cache site assets as content-addressed chunks and serve
them to later visitors, so the site survives origin death.

> **Simulation — programmatic peers, real protocol rules. Not real WebRTC:**
> no browsers are actually connected here. The Python model and the demo page
> implement the protocol rules from [SPEC.md](SPEC.md) faithfully; NAT
> traversal, signaling and real transport are future work, stated plainly.

**Live demo:** https://geltraxgt.github.io/hive-mesh/ — watch the mesh,
then kill the origin. The site keeps serving from peers.

![Origin dead, mesh serving](docs/screenshots/demo-origin-dead.png)
![Kill the origin](docs/screenshots/kill-origin.gif)

## How it works

1. **Content addressing.** Every asset is split into 16 KiB chunks; each
   chunk's id is its SHA-256. A manifest lists asset → chunk ids and commits
   to the whole site with a Merkle-style root. Any chunk from any peer is
   verified against the manifest before use — poisoning is defeated by
   construction, because wrong bytes simply don't hash to the requested id.
2. **Peer cache + relay.** Visitors keep the chunks they download and serve
   them to later visitors. Source selection is score/latency-weighted with
   epsilon exploration, so reliable fast peers get more traffic and new peers
   stay discoverable.
3. **Proof of possession.** Peers claiming to hold a chunk can be audited:
   `sha256(nonce || chunk_data)` must match the challenger's recomputation
   (origin spot-checks / holder peers verify; downloaders verify chunk hashes
   against the manifest regardless).
4. **Peer scoring.** Bounded reputation in [0.05, 2.0]: verified deliveries
   raise it (faster = more), failures decay it multiplicatively. Scores are
   local opinions, never gossiped as facts.
5. **Origin death.** Once chunks are replicated across peers, the origin can
   die and the site keeps serving — frozen at the last manifest, but alive.

Full protocol: [SPEC.md](SPEC.md) (RFC-style, HM-0001) including the abuse
model — free-riding, poisoning, Sybil/eclipse (discussed, not solved),
privacy (peers see which chunks you request).

## Simulation benchmark

`python3 benchmarks/bench.py` — deterministic, seed 42, 2,000 requests,
20 assets, origin killed halfway. Programmatic peers, real protocol rules.

| scenario | peers | fulfilled | avail. after kill | peer hit rate | origin load cut | mean ms | p95 ms | origin-only mean ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| peers-10 | 10 | 2000/2000 | 100% | 89.7% | 99.05% | 20.1 | 182.8 | 100.5 |
| peers-50 | 50 | 2000/2000 | 100% | 97.1% | 99.05% | 66.4 | 273.2 | 100.5 |
| peers-200 | 200 | 2000/2000 | 100% | 98.5% | 99.05% | 89.1 | 207.5 | 100.6 |
| peers-50, 50% churn at kill | 50 | 2000/2000 | 100% | 97.0% | 99.04% | 64.6 | 288.6 | 100.3 |

Honest reading: origin load collapses because a chunk is origin-fetched at
most once before replication — perfect holder discovery and unbounded caches
make this an **upper bound**, not a prediction. Availability saturates at
these parameters; kill the origin *early* (try the demo immediately) and rare
unreplicated chunks are genuinely lost. Mean latency beats origin-only, but
p95 is worse — slow peers exist, and selection is still learning. Latency is a
documented model, not measured network time. Raw data:
[benchmarks/results.json](benchmarks/results.json).

## Quickstart

```bash
git clone https://github.com/GeltraxGT/hive-mesh.git
cd hive-mesh
./bin/hive sim                 # default: 100 peers, 2000 requests, origin dies halfway
./bin/hive sim --peers 50 --churn 0.5 --json
python3 benchmarks/bench.py    # scenario table + benchmarks/results.json
python3 -m unittest discover -s tests -v
```

Python 3.10+, standard library only.

## Layout

- `hive/content.py` — chunking, content ids, manifest + Merkle root, verified assembly
- `hive/node.py` — peer cache, proof of possession, scoring, source selection
- `hive/sim.py` — deterministic simulation (Zipf requests, origin kill, churn)
- `hive/cli.py`, `bin/hive` — CLI
- `SPEC.md` — the protocol, RFC-style
- `web/` — interactive mesh demo (vanilla JS, zero external resources)
- `benchmarks/` — scenario benchmark + recorded results

## Honest limits

- Simulation, not real WebRTC: no NAT traversal, signaling, or real transport.
- Perfect holder discovery and unbounded caches in the sim — metrics are an
  upper bound. Real discovery (DHT/gossip) and eviction will cost hit rate.
- Sybil/eclipse attacks discussed in the SPEC, not solved. Signatures and
  content addressing mean attackers can starve, never forge.
- Privacy: serving peers learn which chunks you requested. No onion routing.
- The site freezes at the last manifest when the origin dies; updates need a
  new manifest from a trusted channel.
- Latency numbers are a model with stated parameters, not measurements.

## What it could become

Real WebRTC data channels with a signaling relay; gossip/DHT holder discovery;
cache eviction policies under storage pressure; signed manifest updates so the
site can evolve after origin death; incentives against free-riding; private
retrieval. Part of the out-of-box connections series — new ways for things to
connect, built as small working examples with honest benchmarks.
