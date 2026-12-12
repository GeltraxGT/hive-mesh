#!/usr/bin/env python3
"""Hive Mesh benchmark scenarios (simulation; not real WebRTC).

Runs the deterministic simulation at 10 / 50 / 200 peers plus a churn
variant (50 peers, half of them going offline when the origin dies),
prints a table, and writes ``benchmarks/results.json`` next to this file
for the coordinator's integration pass. All scenarios share seed 42,
2,000 requests, 20 assets and the default origin kill at 50% of requests,
so the only variable is peer count (and churn).

Usage: ``python benchmarks/bench.py`` from anywhere in a fresh clone;
no install step needed.
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(
    0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)

from hive.sim import SimConfig, run_simulation

LABEL = (
    "Hive Mesh simulation benchmark "
    "(programmatic peers, real protocol rules; not real WebRTC)"
)

SCENARIOS = [
    ("peers-10", SimConfig(peers=10)),
    ("peers-50", SimConfig(peers=50)),
    ("peers-200", SimConfig(peers=200)),
    ("peers-50-churn-0.5", SimConfig(peers=50, churn_fraction=0.5)),
]

# (title, metrics key, column width, value format spec)
_COLUMNS = [
    ("scenario", "name", 20, "<20"),
    ("peers", "peers", 6, ">6"),
    ("fulfilled", "fulfilled", 10, ">10"),
    ("avail@kill", "availability_after_kill", 11, ">11.1%"),
    ("hit rate", "hit_rate", 9, ">9.1%"),
    ("origin B", "origin_bytes", 12, ">12,"),
    ("peer B", "peer_bytes", 14, ">14,"),
    ("load cut", "origin_load_reduction_pct", 9, ">8.2f"),
    ("mean ms", "mean_latency_ms", 9, ">9.2f"),
    ("p95 ms", "p95_latency_ms", 8, ">8.2f"),
    ("base ms", "baseline_mean_latency_ms", 9, ">9.2f"),
]


def run_benchmarks() -> list[dict]:
    """Run every scenario; return one flat metrics dict per scenario."""
    results = []
    for name, config in SCENARIOS:
        metrics = run_simulation(config)
        results.append({"name": name, **metrics})
    return results


def format_table(results: list[dict]) -> str:
    header = " ".join(
        f"{title:<{width}}" if i == 0 else f"{title:>{width}}"
        for i, (title, _, width, _) in enumerate(_COLUMNS)
    )
    lines = [LABEL, "", header, "-" * len(header)]
    for row in results:
        cells = []
        for _, key, _, fmt in _COLUMNS:
            cell = format(row[key], fmt)
            if key == "origin_load_reduction_pct":
                cell += "%"
            cells.append(cell)
        lines.append(" ".join(cells))
    return "\n".join(lines)


def main() -> int:
    results = run_benchmarks()
    print(format_table(results))
    results_path = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "results.json"
    )
    payload = {"label": LABEL, "scenarios": results}
    with open(results_path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True)
        handle.write("\n")
    print(f"\nwrote {results_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
