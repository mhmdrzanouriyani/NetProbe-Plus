"""
NetProbe++ client — reliable UDP file transfer.

Supports Stop-and-Wait (default) and Selective Repeat sliding window (``--mode sliding``).
Phase 3 metrics (RTT samples, transmit attempts) are embedded in JSON logs for dashboards
and experiment harnesses.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import socket
import sys
import time
from pathlib import Path

from common.ack_utils import data_sequences_acknowledged
from common.constants import (
    ArqMode,
    DEFAULT_CHUNK_SIZE,
    DEFAULT_SOCKET_TIMEOUT_S,
    DEFAULT_SLIDING_WINDOW,
    PT_DATA,
    PT_FIN,
    PT_METADATA,
    SEQ_METADATA,
)
from common.metadata import encode_file_metadata
from common.packet import AckPacket, DataPacket, PacketError, decode_datagram
from utils.metrics import append_metrics_csv_row, metrics_from_client_stats, safe_log_stem

MAX_RETRIES = 5



def _configure_udp_socket(sock: socket.socket) -> None:
    """
    Windows: ICMP \"port unreachable\" after sendto can make recvfrom raise
    WinError 10054 (WSAECONNRESET). Disable SIO_UDP_CONNRESET when available,
    and callers still treat ConnectionResetError as \"no datagram yet\".
    """
    if sys.platform != "win32":
        return
    if hasattr(socket, "SIO_UDP_CONNRESET"):
        sock.ioctl(socket.SIO_UDP_CONNRESET, False)  # type: ignore[arg-type]


def _chunk_file(data: bytes, chunk_size: int) -> list[bytes]:
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    return [data[i : i + chunk_size] for i in range(0, len(data), chunk_size)]


def _try_recv_matching_ack(
    sock: socket.socket,
    expected_ack: int,
    deadline: float,
) -> AckPacket | None:
    """Receive until `deadline`; return matching ACK or None on timeout."""
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        sock.settimeout(remaining)
        try:
            raw, _addr = sock.recvfrom(65535)
        except TimeoutError:
            continue
        except OSError as e:
            if sys.platform == "win32" and getattr(e, "winerror", None) == 10054:
                continue
            raise
        try:
            pkt = decode_datagram(raw)
        except PacketError:
            continue
        if not isinstance(pkt, AckPacket):
            continue
        if pkt.ack_number == expected_ack:
            return pkt


def _try_recv_any_ack(sock: socket.socket, deadline: float) -> AckPacket | None:
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        sock.settimeout(min(remaining, 0.25))
        try:
            raw, _addr = sock.recvfrom(65535)
        except TimeoutError:
            continue
        except OSError as e:
            if sys.platform == "win32" and getattr(e, "winerror", None) == 10054:
                continue
            raise
        try:
            pkt = decode_datagram(raw)
        except PacketError:
            continue
        if isinstance(pkt, AckPacket):
            return pkt


def _send_until_acked(
    sock: socket.socket,
    peer: tuple[str, int],
    wire: bytes,
    expected_ack: int,
    timeout_s: float,
    max_retries: int = MAX_RETRIES,
    stats: dict[str, Any] | None = None,
    rtt_samples: list[float] | None = None,
) -> AckPacket:
    """Send `wire` repeatedly until the matching ACK arrives (stop-and-wait)."""
    for attempt in range(1, max_retries + 1):
        if stats is not None and attempt > 1:
            stats["retransmissions"] += 1
        t0 = time.monotonic()
        sock.sendto(wire, peer)
        if stats is not None:
            stats["wire_sends"] = int(stats.get("wire_sends", 0)) + 1
        ack = _try_recv_matching_ack(sock, expected_ack, time.monotonic() + timeout_s)
        if ack is not None:
            if rtt_samples is not None:
                rtt_samples.append(time.monotonic() - t0)
            return ack
        if stats is not None:
            stats["timeouts"] += 1
    raise TimeoutError(f"packet seq={expected_ack} failed after {max_retries} retries")





def _send_sliding_data_phase(
    sock: socket.socket,
    peer: tuple[str, int],
    chunks: list[bytes],
    total: int,
    window_id: int,
    timeout_s: float,
    max_retries: int,
    window_size: int,
    stats: dict,
    rtt_samples: list[float],
    first_sent_at: dict[int, float],
) -> None:
    """Selective Repeat for DATA packets ``0 .. total-1`` (metadata/FIN handled separately)."""
    if window_size < 1:
        raise ValueError("window_size must be >= 1")
    acked: set[int] = set()
    in_flight: dict[int, tuple[bytes, float]] = {}  # seq -> (wire, last_sent_mono)
    next_seq = 0

    def all_data_acked() -> bool:
        return len(acked) >= total

    def apply_ack(ack: AckPacket) -> None:
        newly = data_sequences_acknowledged(ack, total_data_packets=total)
        for s in newly:
            if s in acked:
                continue
            if 0 <= s < total:
                stats["packets_sent"] += 1
            acked.add(s)
            if s in in_flight:
                in_flight.pop(s)
                if s in first_sent_at:
                    rtt_samples.append(time.monotonic() - first_sent_at.pop(s))

    def schedule_sends() -> None:
        nonlocal next_seq
        while (
            next_seq < total
            and len(in_flight) < window_size
            and next_seq not in acked
            and next_seq not in in_flight
        ):
            dp = DataPacket(
                sequence_number=next_seq,
                total_packets=total,
                window_id=window_id,
                payload=chunks[next_seq],
                packet_type=PT_DATA,
            )
            wire = dp.encode()
            now = time.monotonic()
            sock.sendto(wire, peer)
            stats["wire_sends"] = int(stats.get("wire_sends", 0)) + 1
            in_flight[next_seq] = (wire, now)
            if next_seq not in first_sent_at:
                first_sent_at[next_seq] = now
            next_seq += 1

    schedule_sends()

    while not all_data_acked() or in_flight:
        if not in_flight and not all_data_acked():
            schedule_sends()

        if not in_flight and all_data_acked():
            break

        t_now = time.monotonic()
        wake = t_now + min(timeout_s, 0.05)
        for _, ts in in_flight.values():
            wake = min(wake, ts + timeout_s)

        ack = _try_recv_any_ack(sock, wake)
        if ack is not None:
            apply_ack(ack)
            schedule_sends()
            continue

        expired = [s for s, (_, ts) in in_flight.items() if time.monotonic() - ts >= timeout_s]
        if expired:
            stats["timeouts"] += 1
            for s in expired:
                wire, _ = in_flight[s]
                stats["retransmissions"] += 1
                sock.sendto(wire, peer)
                stats["wire_sends"] = int(stats.get("wire_sends", 0)) + 1
                in_flight[s] = (wire, time.monotonic())
                if s not in first_sent_at:
                    first_sent_at[s] = time.monotonic()
            schedule_sends()
        else:
            schedule_sends()

        if stats["timeouts"] > max_retries * (total + 5) * 20:
            raise TimeoutError("sliding window: excessive timeouts; giving up")


def send_file(
    host: str,
    port: int,
    file_path: Path,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    timeout_s: float = DEFAULT_SOCKET_TIMEOUT_S,
    window_id: int = 0,
    max_retries: int = MAX_RETRIES,
    mode: ArqMode = "stopwait",
    window_size: int = DEFAULT_SLIDING_WINDOW,
    logs_dir: Path | None = None,
) -> dict:
    """
    Send ``file_path`` to ``host:port``.

    Returns the statistics dict written to JSON (useful for automated experiments).
    """
    data = file_path.read_bytes()
    chunks = _chunk_file(data, chunk_size)
    total = len(chunks)
    if total >= 2**32:
        raise ValueError("file produces too many chunks for protocol")

    file_sha = hashlib.sha256(data).hexdigest()
    meta_payload = encode_file_metadata(file_path.name, len(data), file_hash=file_sha)

    ld = logs_dir or Path("logs")
    ld.mkdir(parents=True, exist_ok=True)

    rtt_samples: list[float] = []
    first_sent_at: dict[int, float] = {}

    stats: dict = {
        "packets_sent": 0,
        "retransmissions": 0,
        "timeouts": 0,
        "wire_sends": 0,
        "start_time": 0.0,
        "end_time": 0.0,
        "filename": file_path.name,
        "bytes": len(data),
        "host": host,
        "port": port,
        "max_retries": max_retries,
        "chunk_size": chunk_size,
        "timeout_s": timeout_s,
        "mode": mode,
        "window_size": window_size if mode == "sliding" else 1,
        "rtt_samples": rtt_samples,
    }

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        _configure_udp_socket(sock)
        peer = (host, port)

        stats["start_time"] = time.monotonic()

        # --- METADATA (always stop-and-wait) ---
        meta_pkt = DataPacket(
            sequence_number=SEQ_METADATA,
            total_packets=total,
            window_id=window_id,
            payload=meta_payload,
            packet_type=PT_METADATA,
        )
        _send_until_acked(
            sock,
            peer,
            meta_pkt.encode(),
            SEQ_METADATA,
            timeout_s,
            max_retries,
            stats,
            rtt_samples,
        )
        stats["packets_sent"] += 1

        if mode == "stopwait":
            for seq, chunk in enumerate(chunks):
                dp = DataPacket(
                    sequence_number=seq,
                    total_packets=total,
                    window_id=window_id,
                    payload=chunk,
                    packet_type=PT_DATA,
                )
                _send_until_acked(
                    sock,
                    peer,
                    dp.encode(),
                    seq,
                    timeout_s,
                    max_retries,
                    stats,
                    rtt_samples,
                )
                stats["packets_sent"] += 1
        else:
            _send_sliding_data_phase(
                sock,
                peer,
                chunks,
                total,
                window_id,
                timeout_s,
                max_retries,
                window_size,
                stats,
                rtt_samples,
                first_sent_at,
            )

        # --- FIN (stop-and-wait) ---
        fin = DataPacket(
            sequence_number=total,
            total_packets=total,
            window_id=window_id,
            payload=b"",
            packet_type=PT_FIN,
        )
        _send_until_acked(
            sock,
            peer,
            fin.encode(),
            total,
            timeout_s,
            max_retries,
            stats,
            rtt_samples,
        )
        stats["packets_sent"] += 1

        stats["end_time"] = time.monotonic()
        duration = stats["end_time"] - stats["start_time"]

        if rtt_samples:
            stats["rtt_avg_s"] = sum(rtt_samples) / len(rtt_samples)
        else:
            stats["rtt_avg_s"] = None

        retr = int(stats["retransmissions"])
        ps = int(stats["packets_sent"])
        ws = int(stats.get("wire_sends", 0))
        stats["transmit_attempts"] = ws if ws else ps + retr

        print(
            "Transfer complete: "
            f"{stats['bytes']} bytes, {stats['packets_sent']} packets, "
            f"{stats['retransmissions']} retransmissions, {stats['timeouts']} timeouts, "
            f"{duration:.3f} seconds (mode={mode})"
        )

        log_name = f"transfer_{safe_log_stem(file_path.name)}_{int(time.time())}.json"
        (ld / log_name).write_text(json.dumps(stats, indent=2), encoding="utf-8")

        slim = dict(stats)
        slim.pop("rtt_samples", None)
        append_metrics_csv_row(metrics_from_client_stats(slim), ld / "metrics_history.csv")

    return stats


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="NetProbe++ UDP file sender")
    p.add_argument("host", help="server hostname or IP (or simulator listen address)")
    p.add_argument("port", type=int, help="UDP port")
    p.add_argument("file", type=Path, help="file to transfer")
    p.add_argument(
        "--chunk-size",
        type=int,
        default=DEFAULT_CHUNK_SIZE,
        help=f"payload bytes per DATA packet (default {DEFAULT_CHUNK_SIZE})",
    )
    p.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_SOCKET_TIMEOUT_S,
        help="per-packet ACK wait timeout seconds",
    )
    p.add_argument(
        "--max-retries",
        type=int,
        default=MAX_RETRIES,
        help=f"max send attempts per packet before failing (default {MAX_RETRIES})",
    )
    p.add_argument(
        "--mode",
        choices=("stopwait", "sliding"),
        default="stopwait",
        help="ARQ mode: stop-and-wait (default) or selective-repeat sliding window",
    )
    p.add_argument(
        "--window-size",
        type=int,
        default=DEFAULT_SLIDING_WINDOW,
        help="sliding window length in DATA packets (selective repeat)",
    )
    p.add_argument(
        "--logs-dir",
        type=Path,
        default=Path("logs"),
        help="directory for transfer JSON logs",
    )
    args = p.parse_args(argv)

    path = args.file.expanduser().resolve()
    if not path.is_file():
        print(f"not a file: {path}", file=sys.stderr)
        return 2

    try:
        send_file(
            args.host,
            args.port,
            path,
            chunk_size=args.chunk_size,
            timeout_s=args.timeout,
            max_retries=args.max_retries,
            mode=args.mode,
            window_size=args.window_size,
            logs_dir=args.logs_dir.expanduser().resolve(),
        )
    except OSError as e:
        if sys.platform == "win32" and getattr(e, "winerror", None) == 10054:
            print(
                "no response from server (UDP port closed or nothing listening). "
                "Start the server first, e.g.  python -m server.server 9000",
                file=sys.stderr,
            )
        else:
            print(f"socket error: {e}", file=sys.stderr)
        return 1
    except TimeoutError as e:
        print(f"transfer failed: {e}", file=sys.stderr)
        return 1
    except ValueError as e:
        print(f"invalid input: {e}", file=sys.stderr)
        return 2

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
