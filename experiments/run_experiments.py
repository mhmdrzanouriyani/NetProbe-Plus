"""Run automated experiment suites (Phase 4)."""

from __future__ import annotations

import argparse

from experiments.orchestrator import experiment_loss, experiment_packet_sizes, experiment_timeouts


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="NetProbe++ automated experiments")
    p.add_argument(
        "suite",
        choices=("all", "packet-size", "timeout", "loss"),
        help="Which experiment suite to execute",
    )
    args = p.parse_args(argv)

    if args.suite in ("all", "packet-size"):
        print("Running experiment 1: packet size sweep…")
        experiment_packet_sizes()
    if args.suite in ("all", "timeout"):
        print("Running experiment 2: timeout sweep…")
        experiment_timeouts()
    if args.suite in ("all", "loss"):
        print("Running experiment 3: loss sweep…")
        experiment_loss()
    print("Done. CSV files are under experiments/results/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
