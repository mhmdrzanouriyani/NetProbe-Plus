"""
NetProbe++ server — UDP receiver with Stop-and-Wait or Selective Repeat.

Writes reconstructed files under a configurable directory and emits JSON session
logs compatible with ``utils.metrics.merge_client_server_logs``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import socket
import sys
import time
from pathlib import Path

from common.ack_utils import build_sr_ack
from common.constants import (
    ArqMode,
    PT_DATA,
    PT_FIN,
    PT_METADATA,
    SEQ_METADATA,
)
from common.metadata import decode_file_metadata
from common.packet import AckPacket, DataPacket, PacketError, decode_datagram
from utils.metrics import append_metrics_csv_row, metrics_from_server_session, safe_log_stem



def _send_ack(sock: socket.socket, peer: tuple[str, int], ack_number: int, sack_bitmap: int = 0) -> None:
    ap = AckPacket(ack_number=ack_number, sack_bitmap=sack_bitmap)
    sock.sendto(ap.encode(), peer)


def _send_sr_ack(
    sock: socket.socket,
    peer: tuple[str, int],
    rcv_base: int,
    buffered: set[int],
    *,
    total_data_packets: int,
) -> None:
    ap = build_sr_ack(rcv_base, set(buffered), total_data_packets=total_data_packets)
    sock.sendto(ap.encode(), peer)





def run_server(
    bind_host: str,
    port: int,
    output_dir: Path,
    mode: ArqMode = "stopwait",
    logs_dir: Path | None = None,
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    ld = logs_dir or Path("logs")
    ld.mkdir(parents=True, exist_ok=True)

    expected_seq = 0
    state: str = "WAIT_META"  # WAIT_META | RECV
    meta_total: int = 0
    out_path: Path | None = None
    fp = None
    expected_file_hash: str | None = None
    session_stats: dict = {}

    rcv_base = 0
    ooo_buffer: dict[int, bytes] = {}

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind((bind_host, port))
        print(f"listening on {bind_host}:{port}, writing to {output_dir.resolve()} (mode={mode})")

        while True:
            raw, peer = sock.recvfrom(65535)
            try:
                pkt = decode_datagram(raw)
            except PacketError:
                continue

            if not isinstance(pkt, DataPacket):
                continue

            if state == "WAIT_META":
                if pkt.packet_type != PT_METADATA or pkt.sequence_number != SEQ_METADATA:
                    continue
                try:
                    fm = decode_file_metadata(pkt.payload)
                except ValueError:
                    continue
                meta_total = pkt.total_packets
                if meta_total < 0 or meta_total >= 2**32:
                    continue
                safe_name = Path(fm.filename).name
                session_stats = {
                    "filename": "",
                    "packets_received": 0,
                    "duplicate_packets": 0,
                    "total_bytes": 0,
                    "duplicate_payload_bytes": 0,
                    "start_time": 0.0,
                    "end_time": 0.0,
                }
                session_stats["filename"] = safe_name
                session_stats["start_time"] = time.monotonic()
                expected_file_hash = fm.file_hash
                out_path = output_dir / safe_name
                if fp is not None:
                    fp.close()
                    fp = None
                fp = out_path.open("wb")
                expected_seq = 0
                rcv_base = 0
                ooo_buffer.clear()
                state = "RECV"
                _send_ack(sock, peer, SEQ_METADATA, 0)
                print(f"session from {peer}: {safe_name} expect {meta_total} chunks")
                continue

            if state != "RECV" or fp is None:
                continue

            if pkt.packet_type == PT_FIN:
                if pkt.sequence_number == meta_total:
                    if mode == "sliding" and (rcv_base != meta_total or ooo_buffer):
                        _send_sr_ack(sock, peer, rcv_base, set(ooo_buffer.keys()), total_data_packets=meta_total)
                        continue
                    finished_path = out_path
                    fp.close()
                    fp = None
                    _send_ack(sock, peer, meta_total, 0)

                    session_stats["end_time"] = time.monotonic()
                    duration = session_stats["end_time"] - session_stats["start_time"]
                    tb = session_stats["total_bytes"]
                    dup_b = session_stats["duplicate_payload_bytes"]
                    if duration > 0:
                        goodput_bps = tb / duration
                        throughput_bps = (tb + dup_b) / duration
                    else:
                        goodput_bps = 0.0
                        throughput_bps = 0.0

                    session_stats["transfer_duration_s"] = duration
                    session_stats["retransmissions_detected"] = session_stats["duplicate_packets"]
                    session_stats["timeouts"] = None
                    session_stats["goodput_bytes_per_s"] = goodput_bps
                    session_stats["throughput_bytes_per_s"] = throughput_bps
                    session_stats["expected_file_hash"] = expected_file_hash
                    session_stats["arq_mode"] = mode

                    closed_name = finished_path.name if finished_path is not None else "unknown"
                    integrity_ok: bool | None = None
                    actual_hash: str | None = None

                    if expected_file_hash is None:
                        print("integrity skipped (no SHA-256 in metadata)")
                        integrity_ok = None
                    elif finished_path is not None and finished_path.is_file():
                        actual_hash = hashlib.sha256(finished_path.read_bytes()).hexdigest()
                        if actual_hash != expected_file_hash:
                            print(
                                f"ERROR: integrity check FAILED for {closed_name}: "
                                "SHA-256 mismatch (deleting corrupted file)",
                                file=sys.stderr,
                            )
                            try:
                                finished_path.unlink(missing_ok=True)
                            except OSError as e:
                                print(f"ERROR: could not delete corrupted file: {e}", file=sys.stderr)
                            integrity_ok = False
                        else:
                            print("integrity OK")
                            integrity_ok = True
                    else:
                        print(
                            f"ERROR: integrity check FAILED for {closed_name}: output file missing",
                            file=sys.stderr,
                        )
                        integrity_ok = False

                    session_stats["integrity_ok"] = integrity_ok
                    session_stats["actual_file_hash"] = actual_hash

                    log_name = f"session_{safe_log_stem(closed_name)}_{int(time.time())}.json"
                    (ld / log_name).write_text(json.dumps(session_stats, indent=2), encoding="utf-8")
                    append_metrics_csv_row(metrics_from_server_session(session_stats), ld / "metrics_history.csv")

                    print(
                        f"session summary: {closed_name} | packets_received={session_stats['packets_received']} "
                        f"retransmissions_detected={session_stats['duplicate_packets']} "
                        f"timeouts={session_stats['timeouts']} total_bytes={tb} "
                        f"duration_s={duration:.3f} goodput_Bps={goodput_bps:.1f} throughput_Bps={throughput_bps:.1f}"
                    )

                    state = "WAIT_META"
                    out_path = None
                    expected_file_hash = None
                    expected_seq = 0
                    rcv_base = 0
                    ooo_buffer.clear()
                    meta_total = 0
                continue

            if pkt.packet_type != PT_DATA:
                continue

            if pkt.total_packets != meta_total:
                continue

            seq = pkt.sequence_number

            if mode == "stopwait":
                if seq < expected_seq:
                    session_stats["duplicate_packets"] += 1
                    session_stats["duplicate_payload_bytes"] += len(pkt.payload)
                    _send_ack(sock, peer, seq, 0)
                    continue
                if seq != expected_seq:
                    continue
                fp.write(pkt.payload)
                session_stats["packets_received"] += 1
                session_stats["total_bytes"] += len(pkt.payload)
                _send_ack(sock, peer, seq, 0)
                expected_seq = seq + 1
                if expected_seq == meta_total:
                    print(f"all {meta_total} chunks stored, awaiting FIN")
                continue

            # --- Selective repeat ---
            if seq < rcv_base or seq in ooo_buffer:
                session_stats["duplicate_packets"] += 1
                session_stats["duplicate_payload_bytes"] += len(pkt.payload)
                _send_sr_ack(sock, peer, rcv_base, set(ooo_buffer.keys()), total_data_packets=meta_total)
                continue

            if seq == rcv_base:
                fp.write(pkt.payload)
                session_stats["packets_received"] += 1
                session_stats["total_bytes"] += len(pkt.payload)
                rcv_base += 1
                while rcv_base in ooo_buffer:
                    blob = ooo_buffer.pop(rcv_base)
                    fp.write(blob)
                    session_stats["packets_received"] += 1
                    session_stats["total_bytes"] += len(blob)
                    rcv_base += 1
                _send_sr_ack(sock, peer, rcv_base, set(ooo_buffer.keys()), total_data_packets=meta_total)
                if rcv_base == meta_total:
                    print(f"all {meta_total} chunks stored, awaiting FIN")
                continue

            if seq > rcv_base:
                ooo_buffer[seq] = pkt.payload
                _send_sr_ack(sock, peer, rcv_base, set(ooo_buffer.keys()), total_data_packets=meta_total)
                continue


def main(argv: list[str] | None = None) -> int:
    """Entry point for the NetProbe++ server CLI."""
    parser = argparse.ArgumentParser(description="NetProbe++ UDP file receiver")
    parser.add_argument(
        "--host",
        default="0.0.0.0",
        help="bind address (default 0.0.0.0)",
    )
    parser.add_argument("port", type=int, help="UDP port")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("received"),
        help="directory for reconstructed files",
    )
    parser.add_argument(
        "--mode",
        choices=("stopwait", "sliding"),
        default="stopwait",
        help="receiver ARQ strategy (must match client mode)",
    )
    parser.add_argument(
        "--logs-dir",
        type=Path,
        default=Path("logs"),
        help="directory for session JSON logs",
    )
    args = parser.parse_args(argv)
    try:
        run_server(
            args.host,
            args.port,
            args.output_dir.expanduser().resolve(),
            mode=args.mode,
            logs_dir=args.logs_dir.expanduser().resolve(),
        )
    except KeyboardInterrupt:
        print("\nshutting down", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
