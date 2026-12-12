"""Command line interface for Hive Mesh.

Usage: ``hive sim [--peers N] [--requests N] [--assets N] [--seed N]
[--churn F] [--json]`` (also ``python -m hive sim ...``).

Exit codes: 0 success, 2 usage error (unknown/missing subcommand, bad or
out-of-range arguments), 1 runtime error (the simulation itself failed).

The simulation import is deferred into :func:`main` so that ``--help`` and
usage errors work even if the core modules are unavailable, and so an
import failure surfaces as a clean exit 1 instead of a traceback.
"""

from __future__ import annotations

import argparse
import json
import sys

__all__ = ["main"]

_LABEL = "Hive Mesh simulation (programmatic peers, real protocol rules; not real WebRTC)"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hive",
        description=(
            "Hive Mesh: visitors relay for each other. "
            "Simulation — programmatic peers, real protocol rules; "
            "not real WebRTC."
        ),
    )
    subparsers = parser.add_subparsers(dest="command")
    sim = subparsers.add_parser(
        "sim",
        help="run the peer-mesh simulation (origin dies halfway by default)",
    )
    sim.add_argument("--peers", type=int, default=100, help="peer count (default 100)")
    sim.add_argument(
        "--requests", type=int, default=2000, help="request count (default 2000)"
    )
    sim.add_argument("--assets", type=int, default=20, help="asset count (default 20)")
    sim.add_argument("--seed", type=int, default=42, help="RNG seed (default 42)")
    sim.add_argument(
        "--churn",
        type=float,
        default=0.0,
        help="fraction of peers going offline when the origin dies (default 0.0)",
    )
    sim.add_argument(
        "--json",
        action="store_true",
        help="print metrics as JSON instead of a human-readable table",
    )
    return parser


def _format_table(metrics: dict) -> str:
    rows = [
        ("peers", f"{metrics['peers']}"),
        ("requests", f"{metrics['requests']}"),
        ("assets", f"{metrics['assets']}"),
        ("seed", f"{metrics['seed']}"),
        ("fulfilled", f"{metrics['fulfilled']} / {metrics['requests']}"),
        (
            "availability after origin kill",
            f"{metrics['fulfilled_after_kill']} / "
            f"{metrics['requests_after_kill']} "
            f"({metrics['availability_after_kill']:.1%})",
        ),
        ("peer chunk fetches", f"{metrics['peer_requests']}"),
        ("origin chunk fetches", f"{metrics['origin_requests']}"),
        ("peer hit rate", f"{metrics['hit_rate']:.1%}"),
        ("peer bytes", f"{metrics['peer_bytes']:,}"),
        ("origin bytes", f"{metrics['origin_bytes']:,}"),
        ("baseline origin bytes", f"{metrics['baseline_origin_bytes']:,}"),
        ("origin load reduction", f"{metrics['origin_load_reduction_pct']:.2f}%"),
        ("mean latency", f"{metrics['mean_latency_ms']:.2f} ms"),
        ("p95 latency", f"{metrics['p95_latency_ms']:.2f} ms"),
        ("baseline mean latency", f"{metrics['baseline_mean_latency_ms']:.2f} ms"),
    ]
    width = max(len(name) for name, _ in rows)
    lines = [_LABEL, ""]
    lines.extend(f"{name:<{width}}  {value}" for name, value in rows)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """Entry point. Returns 0 (ok), 2 (usage error) or 1 (runtime error)."""
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:  # argparse errors (2) and --help (0)
        return int(exc.code or 0)

    if args.command != "sim":
        parser.print_help(sys.stderr)
        return 2

    # Range-check here (mirroring SimConfig.validate) so usage errors are
    # exit 2 even if the simulation modules cannot be loaded.
    for name, value, ok in (
        ("--peers", args.peers, args.peers >= 1),
        ("--requests", args.requests, args.requests >= 0),
        ("--assets", args.assets, args.assets >= 1),
        ("--churn", args.churn, 0.0 <= args.churn <= 1.0),
    ):
        if not ok:
            print(f"error: {name} value out of range: {value}", file=sys.stderr)
            return 2

    try:
        from hive.sim import SimConfig, run_simulation
    except Exception as exc:  # core modules unavailable / broken
        print(f"error: could not load simulation: {exc}", file=sys.stderr)
        return 1

    config = SimConfig(
        peers=args.peers,
        requests=args.requests,
        assets=args.assets,
        seed=args.seed,
        churn_fraction=args.churn,
    )
    try:
        metrics = run_simulation(config)
    except ValueError as exc:  # out-of-range argument values
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # unexpected runtime failure
        print(f"error: simulation failed: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(metrics, indent=2, sort_keys=True))
    else:
        print(_format_table(metrics))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
