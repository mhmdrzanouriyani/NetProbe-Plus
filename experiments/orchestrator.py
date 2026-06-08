"""
Experiment orchestration (Phase 4).

Spawns the real server, optional impairment proxy, and client subprocesses, then
parses the newest JSON logs under ``logs/`` to build a consolidated CSV row.

This module is intentionally CLI-agnostic so ``experiments/run_experiments.py``
can compose higher-level sweeps.
"""

from __future__ import annotations

import csv
import json
import os
import signal
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from utils.metrics import merge_client_server_logs, write_metrics_json


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _pick_free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    _, p = s.getsockname()
    s.close()
    return int(p)


def _latest_json(logs_dir: Path, pattern: str) -> dict[str, Any] | None:
    files = sorted(logs_dir.glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        return None
    return json.loads(files[0].read_text(encoding="utf-8"))


def _snapshot_names(logs_dir: Path, pattern: str) -> set[str]:
    return {p.name for p in logs_dir.glob(pattern)}


def _newest_excluding(logs_dir: Path, pattern: str, excluded: set[str]) -> dict[str, Any] | None:
    candidates = [p for p in logs_dir.glob(pattern) if p.name not in excluded]
    if not candidates:
        return None
    latest = max(candidates, key=lambda p: p.stat().st_mtime)
    return json.loads(latest.read_text(encoding="utf-8"))


def _terminate(proc: subprocess.Popen[Any] | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    if sys.platform == "win32":
        proc.terminate()
    else:
        proc.send_signal(signal.SIGTERM)
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        proc.kill()


@dataclass(slots=True)
class ExperimentPaths:
    root: Path
    logs_dir: Path
    results_dir: Path
    test_file: Path


def default_paths() -> ExperimentPaths:
    root = _repo_root()
    return ExperimentPaths(
        root=root,
        logs_dir=root / "logs",
        results_dir=root / "experiments" / "results",
        test_file=root / "test_files" / "sample.txt",
    )


def _python() -> str:
    return sys.executable


def _row_from_logs(
    client: Mapping[str, Any],
    server: Mapping[str, Any],
    *,
    experiment: str,
    variant: str,
    extra: dict[str, Any],
) -> dict[str, Any]:
    m = merge_client_server_logs(client, server, experiment=experiment, variant=variant)
    flat = m.to_json_dict()
    if m.average_rtt_s is not None:
        flat["avg_rtt_ms"] = float(m.average_rtt_s) * 1000.0
    for k in ("chunk_size", "timeout_s", "mode", "window_size", "wire_sends"):
        if k in client:
            flat[k] = client[k]
    flat.update(extra)
    return flat


def run_single_transfer(
    *,
    chunk_size: int = 1024,
    timeout_s: float = 2.0,
    loss_rate: float = 0.0,
    delay_min_ms: float = 0.0,
    delay_max_ms: float = 0.0,
    dup_rate: float = 0.0,
    reorder_prob: float = 0.0,
    simulator_enabled: bool = True,
    mode: str = "stopwait",
    window_size: int = 8,
    experiment: str = "manual",
    variant: str = "",
    paths: ExperimentPaths | None = None,
) -> dict[str, Any]:
    """
    Run one full transfer (server [+ simulator] + client) and return merged metrics as dict.
    """
    p = paths or default_paths()
    p.logs_dir.mkdir(parents=True, exist_ok=True)
    p.results_dir.mkdir(parents=True, exist_ok=True)

    server_port = _pick_free_port()
    sim_listen_port = _pick_free_port()

    env = os.environ.copy()
    env["PYTHONPATH"] = str(p.root) + os.pathsep + env.get("PYTHONPATH", "")

    server_cmd = [
        _python(),
        "-m",
        "server.server",
        str(server_port),
        "--host",
        "127.0.0.1",
        "--output-dir",
        str(p.root / "received"),
        "--logs-dir",
        str(p.logs_dir),
        "--mode",
        mode,
    ]
    server = subprocess.Popen(server_cmd, cwd=str(p.root), env=env)

    time.sleep(0.35)
    if server.poll() is not None:
        raise RuntimeError("server process exited early")

    before_transfer = _snapshot_names(p.logs_dir, "transfer_*.json")
    before_session = _snapshot_names(p.logs_dir, "session_*.json")

    sim: subprocess.Popen[Any] | None = None
    client_host = "127.0.0.1"
    client_port = server_port

    use_sim = simulator_enabled and (
        loss_rate > 0.0
        or dup_rate > 0.0
        or reorder_prob > 0.0
        or delay_max_ms > 0.0
    )
    if use_sim:
        sim_cmd = [
            _python(),
            "-m",
            "simulator.proxy",
            "--listen-host",
            "127.0.0.1",
            "--listen-port",
            str(sim_listen_port),
            "--target-host",
            "127.0.0.1",
            "--target-port",
            str(server_port),
            "--loss-rate",
            str(loss_rate),
            "--delay-min",
            str(delay_min_ms),
            "--delay-max",
            str(delay_max_ms),
            "--dup-rate",
            str(dup_rate),
            "--reorder-prob",
            str(reorder_prob),
            "--simulator",
            "on",
        ]
        sim = subprocess.Popen(sim_cmd, cwd=str(p.root), env=env)
        time.sleep(0.25)
        client_port = sim_listen_port

    client_cmd = [
        _python(),
        "-m",
        "client.client",
        client_host,
        str(client_port),
        str(p.test_file),
        "--chunk-size",
        str(chunk_size),
        "--timeout",
        str(timeout_s),
        "--mode",
        mode,
        "--window-size",
        str(window_size),
        "--logs-dir",
        str(p.logs_dir),
    ]
    rc = subprocess.call(client_cmd, cwd=str(p.root), env=env)

    time.sleep(0.35)

    client_log = _newest_excluding(p.logs_dir, "transfer_*.json", before_transfer)
    server_log = _newest_excluding(p.logs_dir, "session_*.json", before_session)

    _terminate(sim)
    _terminate(server)

    if rc != 0 or client_log is None or server_log is None:
        raise RuntimeError(f"transfer failed rc={rc} client_log={client_log is not None} server_log={server_log is not None}")

    extra = {
        "experiment": experiment,
        "variant": variant,
        "loss_rate": loss_rate,
        "delay_min_ms": delay_min_ms,
        "delay_max_ms": delay_max_ms,
        "dup_rate": dup_rate,
        "reorder_prob": reorder_prob,
        "simulator_enabled": bool(use_sim),
        "client_rc": rc,
    }
    row = _row_from_logs(client_log, server_log, experiment=experiment, variant=variant, extra=extra)

    ts = int(time.time())
    merged_path = p.results_dir / f"merged_{experiment}_{variant or 'row'}_{ts}.json"
    merged_path.write_text(json.dumps(row, indent=2), encoding="utf-8")

    m = merge_client_server_logs(client_log, server_log, experiment=experiment, variant=variant)
    write_metrics_json(m, p.logs_dir / f"metrics_merged_experiment_{experiment}_{ts}.json")

    return row


def append_results_csv(row: dict[str, Any], csv_path: Path) -> None:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    fieldnames: list[str] = []
    if csv_path.is_file():
        with csv_path.open(encoding="utf-8", newline="") as f:
            r = csv.DictReader(f)
            fieldnames = list(r.fieldnames or [])
            rows.extend(list(r))
    fieldnames = sorted(set(fieldnames) | set(row.keys()))
    rows.append(row)
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        for old in rows:
            w.writerow({k: old.get(k, "") for k in fieldnames})


def experiment_packet_sizes(csv_path: Path | None = None) -> Path:
    p = default_paths()
    out = csv_path or (p.results_dir / "experiment_packet_sizes.csv")
    sizes = [512, 1024, 2048, 4096]
    for cs in sizes:
        row = run_single_transfer(
            chunk_size=cs,
            timeout_s=2.0,
            loss_rate=0.0,
            experiment="packet_size",
            variant=str(cs),
        )
        append_results_csv(row, out)
    return out


def experiment_timeouts(csv_path: Path | None = None) -> Path:
    p = default_paths()
    out = csv_path or (p.results_dir / "experiment_timeouts.csv")
    for tmo in (0.5, 1.0, 2.0, 5.0):
        row = run_single_transfer(
            chunk_size=1024,
            timeout_s=tmo,
            loss_rate=0.0,
            experiment="timeout",
            variant=str(tmo),
        )
        append_results_csv(row, out)
    return out


def experiment_loss(csv_path: Path | None = None) -> Path:
    p = default_paths()
    out = csv_path or (p.results_dir / "experiment_loss.csv")
    for loss in (0.0, 0.05, 0.10, 0.20):
        row = run_single_transfer(
            chunk_size=1024,
            timeout_s=2.0,
            loss_rate=loss,
            experiment="loss",
            variant=str(loss),
        )
        append_results_csv(row, out)
    return out
