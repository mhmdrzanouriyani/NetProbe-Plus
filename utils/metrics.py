"""
Reusable metrics model and exporters (Phase 3).

This module is intentionally free of socket code so dashboards, experiments,
and offline tooling can import the same structures used by the client/server.
"""

from __future__ import annotations

import csv
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping



def safe_log_stem(name: str) -> str:
    """
    Sanitise a filename for use as a log file stem.

    Keeps alphanumeric characters, dots, underscores, and hyphens; replaces
    everything else with _. Truncates to 200 characters so paths stay
    short on all platforms.
    """
    return "".join(c if c.isalnum() or c in "._-" else "_" for c in name)[:200] or "file"


@dataclass(slots=True)
class TransferMetrics:
    """
    Canonical end-to-end metrics for one transfer attempt.

    Fields are JSON-serialisable primitives so logs and Streamlit can consume
    them without extra adapters.
    """

    role: str  # "client" | "server" | "merged"
    filename: str = ""
    bytes_application: int = 0
    completion_time_s: float = 0.0
    throughput_bytes_per_s: float = 0.0
    goodput_bytes_per_s: float = 0.0
    retransmission_count: int = 0
    retransmission_rate: float = 0.0
    packet_loss_rate_estimate: float = 0.0
    duplicate_packet_count: int = 0
    average_rtt_s: float | None = None
    timeout_count: int = 0
    packets_sent: int | None = None
    packets_received: int | None = None
    transmit_attempts: int | None = None
    host: str | None = None
    port: int | None = None
    chunk_size: int | None = None
    timeout_s: float | None = None
    mode: str | None = None
    window_size: int | None = None
    integrity_ok: bool | None = None
    experiment: str | None = None
    variant: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def to_json_dict(self) -> dict[str, Any]:
        """Flatten to a JSON-friendly dict (``extra`` merged last)."""
        out: dict[str, Any] = {}
        for name in type(self).__dataclass_fields__:
            if name == "extra":
                continue
            v = getattr(self, name)
            if v is not None:
                out[name] = v
        out.update(self.extra)
        return out


def _safe_float(x: Any, default: float = 0.0) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def _safe_int(x: Any, default: int = 0) -> int:
    try:
        return int(x)
    except (TypeError, ValueError):
        return default


def merge_client_server_logs(
    client: Mapping[str, Any],
    server: Mapping[str, Any],
    *,
    experiment: str | None = None,
    variant: str | None = None,
) -> TransferMetrics:
    """
    Merge a client transfer JSON blob with a server session JSON blob.

    Prefer server-side timing and good/throughput when present because the
    receiver observes duplicate payload bytes on the wire.
    """
    duration = _safe_float(server.get("transfer_duration_s"))
    if duration <= 0.0 and client:
        duration = max(0.0, _safe_float(client.get("end_time")) - _safe_float(client.get("start_time")))
    tb = _safe_int(server.get("total_bytes"), _safe_int(client.get("bytes")))
    dup_b = _safe_int(server.get("duplicate_payload_bytes"))
    dup_pkts = _safe_int(server.get("duplicate_packets"))
    retrans = _safe_int(client.get("retransmissions"))
    timeouts = _safe_int(client.get("timeouts"))
    packets_sent = _safe_int(client.get("packets_sent"))
    wire_sends = _safe_int(client.get("wire_sends"))
    transmit_attempts = wire_sends if wire_sends > 0 else packets_sent + retrans

    gput = _safe_float(server.get("goodput_bytes_per_s"))
    thr = _safe_float(server.get("throughput_bytes_per_s"))
    if duration > 0 and gput == 0.0:
        gput = tb / duration
    if duration > 0 and thr == 0.0:
        thr = (tb + dup_b) / duration

    rtt_avg = None
    if client.get("rtt_avg_s") is not None:
        rtt_avg = _safe_float(client.get("rtt_avg_s"))
    elif client.get("rtt_samples"):
        samples = client["rtt_samples"]
        if isinstance(samples, list) and samples:
            rtt_avg = sum(map(float, samples)) / len(samples)

    loss_est = 0.0
    if transmit_attempts > 0:
        loss_est = retrans / transmit_attempts

    retr_rate = 0.0
    if packets_sent > 0:
        retr_rate = retrans / packets_sent

    return TransferMetrics(
        role="merged",
        filename=str(server.get("filename") or client.get("filename") or ""),
        bytes_application=tb,
        completion_time_s=duration,
        throughput_bytes_per_s=thr,
        goodput_bytes_per_s=gput,
        retransmission_count=retrans,
        retransmission_rate=retr_rate,
        packet_loss_rate_estimate=loss_est,
        duplicate_packet_count=dup_pkts,
        average_rtt_s=rtt_avg,
        timeout_count=timeouts,
        packets_sent=packets_sent,
        packets_received=_safe_int(server.get("packets_received")),
        transmit_attempts=transmit_attempts,
        host=str(client.get("host")) if client.get("host") is not None else None,
        port=_safe_int(client.get("port"), 0) or None,
        chunk_size=_safe_int(client.get("chunk_size"), 0) or None,
        timeout_s=_safe_float(client.get("timeout_s")) or None,
        mode=str(client.get("mode")) if client.get("mode") else None,
        window_size=_safe_int(client.get("window_size"), 0) or None,
        integrity_ok=server.get("integrity_ok") if "integrity_ok" in server else None,
        experiment=experiment,
        variant=variant,
        extra={
            "expected_file_hash": server.get("expected_file_hash"),
            "actual_file_hash": server.get("actual_file_hash"),
        },
    )


def write_metrics_json(metrics: TransferMetrics, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(metrics.to_json_dict(), indent=2), encoding="utf-8")


def append_metrics_csv_row(metrics: TransferMetrics, path: Path) -> None:
    """Append one flattened row; rebuild CSV if schema grows between releases."""
    path.parent.mkdir(parents=True, exist_ok=True)
    flat = metrics.to_json_dict()
    flat["timestamp_unix"] = int(time.time())

    rows: list[dict[str, Any]] = []
    fieldnames: list[str] = []
    if path.is_file():
        with path.open(encoding="utf-8", newline="") as f:
            r = csv.DictReader(f)
            fieldnames = list(r.fieldnames or [])
            rows.extend(list(r))
    fieldnames = sorted(set(fieldnames) | set(flat.keys()))
    rows.append(flat)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        for row in rows:
            w.writerow({k: row.get(k, "") for k in fieldnames})


def write_merged_transfer_logs(
    client_log: Mapping[str, Any],
    server_log: Mapping[str, Any],
    logs_dir: Path,
    *,
    experiment: str | None = None,
    variant: str | None = None,
) -> tuple[Path, Path]:
    """
    Persist merged metrics as JSON + append to the global CSV history.

    Returns paths ``(json_path, csv_path)``.
    """
    logs_dir.mkdir(parents=True, exist_ok=True)
    m = merge_client_server_logs(client_log, server_log, experiment=experiment, variant=variant)
    ts = int(time.time())
    stem = "".join(c if c.isalnum() or c in "._-" else "_" for c in m.filename)[:120] or "run"
    json_path = logs_dir / f"metrics_merged_{stem}_{ts}.json"
    csv_path = logs_dir / "metrics_history.csv"
    write_metrics_json(m, json_path)
    append_metrics_csv_row(m, csv_path)
    return json_path, csv_path


def metrics_from_client_stats(stats: Mapping[str, Any]) -> TransferMetrics:
    """Build ``TransferMetrics`` from a client-side ``transfer_*.json`` dict."""
    duration = max(0.0, _safe_float(stats.get("end_time")) - _safe_float(stats.get("start_time")))
    retr = _safe_int(stats.get("retransmissions"))
    packets = _safe_int(stats.get("packets_sent"))
    wire = _safe_int(stats.get("wire_sends"))
    tx = wire if wire > 0 else packets + retr
    rtt_avg = _safe_float(stats["rtt_avg_s"]) if stats.get("rtt_avg_s") is not None else None
    loss_est = (retr / tx) if tx > 0 else 0.0
    retr_rate = (retr / packets) if packets > 0 else 0.0
    tb = _safe_int(stats.get("bytes"))
    gput = (tb / duration) if duration > 0 else 0.0
    return TransferMetrics(
        role="client",
        filename=str(stats.get("filename", "")),
        bytes_application=tb,
        completion_time_s=duration,
        throughput_bytes_per_s=gput,
        goodput_bytes_per_s=gput,
        retransmission_count=retr,
        retransmission_rate=retr_rate,
        packet_loss_rate_estimate=loss_est,
        duplicate_packet_count=0,
        average_rtt_s=rtt_avg,
        timeout_count=_safe_int(stats.get("timeouts")),
        packets_sent=packets,
        transmit_attempts=tx,
        host=str(stats["host"]) if stats.get("host") is not None else None,
        port=_safe_int(stats.get("port"), 0) or None,
        chunk_size=_safe_int(stats.get("chunk_size"), 0) or None,
        timeout_s=_safe_float(stats.get("timeout_s")) or None,
        mode=str(stats["mode"]) if stats.get("mode") else None,
        window_size=_safe_int(stats.get("window_size"), 0) or None,
    )


def metrics_from_server_session(session: Mapping[str, Any]) -> TransferMetrics:
    """Build ``TransferMetrics`` from a server ``session_*.json`` dict."""
    duration = _safe_float(session.get("transfer_duration_s"))
    tb = _safe_int(session.get("total_bytes"))
    dup_b = _safe_int(session.get("duplicate_payload_bytes"))
    dup_pkts = _safe_int(session.get("duplicate_packets"))
    thr = _safe_float(session.get("throughput_bytes_per_s"))
    gput = _safe_float(session.get("goodput_bytes_per_s"))
    if duration > 0 and thr == 0.0:
        thr = (tb + dup_b) / duration
    if duration > 0 and gput == 0.0:
        gput = tb / duration
    return TransferMetrics(
        role="server",
        filename=str(session.get("filename", "")),
        bytes_application=tb,
        completion_time_s=duration,
        throughput_bytes_per_s=thr,
        goodput_bytes_per_s=gput,
        retransmission_count=_safe_int(session.get("retransmissions_detected")),
        retransmission_rate=0.0,
        packet_loss_rate_estimate=0.0,
        duplicate_packet_count=dup_pkts,
        average_rtt_s=None,
        timeout_count=0 if session.get("timeouts") is None else _safe_int(session.get("timeouts")),
        packets_received=_safe_int(session.get("packets_received")),
        integrity_ok=session.get("integrity_ok") if "integrity_ok" in session else None,
        extra={"arq_mode": session.get("arq_mode")},
    )
