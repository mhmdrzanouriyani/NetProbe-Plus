"""
Publication-style plots from experiment CSVs (Phase 5).

Reads ``experiments/results/*.csv`` produced by ``experiments.orchestrator`` and
writes PNGs under ``analysis/plots/``.
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

import matplotlib.pyplot as plt


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def _f(row: dict[str, str], key: str, default: float = 0.0) -> float:
    try:
        v = row.get(key, "")
        if v is None or v == "":
            return default
        return float(v)
    except ValueError:
        return default


def _plot_xy(xs, ys, title: str, xlabel: str, ylabel: str, out: Path) -> None:
    plt.figure(figsize=(8, 5))
    plt.plot(xs, ys, marker="o", linewidth=2)
    plt.title(title)
    plt.xlabel(xlabel)
    plt.ylabel(ylabel)
    plt.grid(True, alpha=0.3)
    plt.tight_layout()
    out.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(out, dpi=200)
    plt.close()


def generate_from_results(results_dir: Path, plots_dir: Path) -> None:
    ps = results_dir / "experiment_packet_sizes.csv"
    if ps.is_file():
        rows = _read_csv(ps)
        xs = [int(float(r.get("chunk_size") or r.get("variant") or 0)) for r in rows]
        thr = [_f(r, "throughput_bytes_per_s") for r in rows]
        gp = [_f(r, "goodput_bytes_per_s") for r in rows]
        ct = [_f(r, "completion_time_s") for r in rows]
        rr = [_f(r, "retransmission_rate") for r in rows]
        _plot_xy(xs, thr, "Throughput vs Packet Size", "Chunk size (bytes)", "Throughput (B/s)", plots_dir / "throughput_vs_packet_size.png")
        _plot_xy(xs, gp, "Goodput vs Packet Size", "Chunk size (bytes)", "Goodput (B/s)", plots_dir / "goodput_vs_packet_size.png")
        _plot_xy(xs, ct, "Completion Time vs Packet Size", "Chunk size (bytes)", "Completion time (s)", plots_dir / "completion_time_vs_packet_size.png")

    loss_csv = results_dir / "experiment_loss.csv"
    if loss_csv.is_file():
        rows = _read_csv(loss_csv)
        xs = [100.0 * _f(r, "loss_rate") for r in rows]
        rr = [_f(r, "retransmission_rate") for r in rows]
        thr = [_f(r, "throughput_bytes_per_s") for r in rows]
        _plot_xy(xs, rr, "Retransmission Rate vs Loss", "Loss (%)", "Retransmission rate", plots_dir / "retransmission_rate_vs_loss.png")
        _plot_xy(xs, thr, "Throughput vs Loss", "Loss (%)", "Throughput (B/s)", plots_dir / "throughput_vs_loss.png")

    tmo_csv = results_dir / "experiment_timeouts.csv"
    if tmo_csv.is_file():
        rows = _read_csv(tmo_csv)
        xs = [_f(r, "timeout_s") if r.get("timeout_s") else _f(r, "variant") for r in rows]
        ct = [_f(r, "completion_time_s") for r in rows]
        _plot_xy(xs, ct, "Completion Time vs Timeout", "Timeout (s)", "Completion time (s)", plots_dir / "completion_time_vs_timeout.png")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Generate plots from experiment CSVs")
    p.add_argument(
        "--results-dir",
        type=Path,
        default=Path("experiments/results"),
        help="directory containing experiment_*.csv",
    )
    p.add_argument(
        "--plots-dir",
        type=Path,
        default=Path("analysis/plots"),
        help="output directory for PNG files",
    )
    args = p.parse_args(argv)
    generate_from_results(args.results_dir.expanduser().resolve(), args.plots_dir.expanduser().resolve())
    print(f"Wrote plots under {args.plots_dir.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
