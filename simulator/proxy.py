"""
UDP impairment proxy (Phase 2).

Sits transparently between the NetProbe++ client and server: the client targets
the proxy listen address; the proxy forwards to the real server. ACKs follow
the reverse path through the same impairment model.

Uses a background scheduler thread and a monotonic-time priority queue so delayed
datagrams are released without blocking the recv loop.
"""

from __future__ import annotations

import argparse
import heapq
import random
import socket
import sys
import threading
import time
from dataclasses import dataclass, field

from simulator.config import SimulatorConfig


@dataclass(order=True)
class _Scheduled:
    deliver_at: float
    tie: int
    payload: bytes = field(compare=False)
    dest: tuple[str, int] = field(compare=False)


class ImpairedUdpProxy:
    """
    Single-socket UDP relay with optional loss, delay, duplication, and reordering.

    Only one active client session is tracked at a time (last source address
    wins), which matches the university experiment harness.
    """

    def __init__(
        self,
        listen_host: str,
        listen_port: int,
        target_host: str,
        target_port: int,
        config: SimulatorConfig,
    ) -> None:
        self._listen = (listen_host, listen_port)
        self._target = (target_host, target_port)
        self._cfg = config
        self._lock = threading.Lock()
        self._client_peer: tuple[str, int] | None = None
        self._heap: list[_Scheduled] = []
        self._tie = 0
        self._cv = threading.Condition(self._lock)
        self._shutdown = False
        self._reorder_c2s: list[tuple[bytes, tuple[str, int]]] = []
        self._reorder_s2c: list[tuple[bytes, tuple[str, int]]] = []
        self._worker: threading.Thread | None = None

    def start(self) -> None:
        """Spawn the delivery worker thread."""
        self._worker = threading.Thread(target=self._run_scheduler, name="np-sim-deliver", daemon=True)
        self._worker.start()

    def shutdown(self) -> None:
        """Signal worker to exit and wait briefly."""
        with self._cv:
            self._shutdown = True
            self._cv.notify_all()
        if self._worker and self._worker.is_alive():
            self._worker.join(timeout=2.0)

    def _schedule(self, payload: bytes, dest: tuple[str, int]) -> None:
        """Enqueue one impaired forward toward ``dest``."""
        cfg = self._cfg
        if not cfg.enabled:
            self._raw_send(payload, dest)
            return
        if cfg.loss_rate > 0.0 and random.random() < cfg.loss_rate:
            return
        delay_s = 0.0
        if cfg.delay_max_ms > 0.0:
            delay_s = random.uniform(cfg.delay_min_ms, cfg.delay_max_ms) / 1000.0
        deliver_at = time.monotonic() + delay_s
        with self._cv:
            self._tie += 1
            heapq.heappush(self._heap, _Scheduled(deliver_at, self._tie, payload, dest))
            self._cv.notify_all()

    def _raw_send(self, payload: bytes, dest: tuple[str, int], sock: socket.socket | None = None) -> None:
        s = sock or self._sock
        s.sendto(payload, dest)

    def _run_scheduler(self) -> None:
        while True:
            with self._cv:
                while not self._heap and not self._shutdown:
                    self._cv.wait(timeout=0.5)
                if self._shutdown and not self._heap:
                    return
                if not self._heap:
                    continue
                item = self._heap[0]
                now = time.monotonic()
                wait = item.deliver_at - now
                if wait > 0:
                    self._cv.wait(timeout=min(wait, 0.25))
                    continue
                heapq.heappop(self._heap)
            try:
                self._raw_send(item.payload, item.dest)
            except OSError as e:
                print(f"[simulator] send error: {e}", file=sys.stderr)

    def _handle_incoming(self, data: bytes, addr: tuple[str, int], sock: socket.socket) -> None:
        if addr == self._target:
            # Server -> client
            with self._lock:
                peer = self._client_peer
            if peer is None:
                return
            dest = peer
        else:
            with self._lock:
                self._client_peer = addr
            dest = self._target

        cfg = self._cfg
        if not cfg.enabled:
            self._raw_send(data, dest, sock)
            return

        # Optional pairwise reordering per direction (buffers two datagrams).
        if cfg.reorder_probability > 0.0:
            buf = self._reorder_c2s if dest == self._target else self._reorder_s2c
            buf.append((data, dest))
            if len(buf) < 2:
                return
            (a, da), (b, db) = buf[0], buf[1]
            buf.clear()
            if random.random() < cfg.reorder_probability:
                self._enqueue_with_dup(b, db, sock)
                self._enqueue_with_dup(a, da, sock)
            else:
                self._enqueue_with_dup(a, da, sock)
                self._enqueue_with_dup(b, db, sock)
            return

        self._enqueue_with_dup(data, dest, sock)

    def _enqueue_with_dup(
        self,
        data: bytes,
        dest: tuple[str, int],
        sock: socket.socket,
    ) -> None:
        cfg = self._cfg
        self._schedule(data, dest)
        if cfg.duplicate_rate > 0.0 and random.random() < cfg.duplicate_rate:
            self._schedule(data, dest)

    def serve_forever(self) -> None:
        """Bind the listen socket and relay until interrupted."""
        self.start()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            self._sock = sock
            sock.bind(self._listen)
            print(
                f"[simulator] listening {self._listen[0]}:{self._listen[1]} -> "
                f"{self._target[0]}:{self._target[1]} | enabled={self._cfg.enabled} "
                f"loss={self._cfg.loss_rate} delay_ms=[{self._cfg.delay_min_ms},{self._cfg.delay_max_ms}] "
                f"dup={self._cfg.duplicate_rate} reorder_p={self._cfg.reorder_probability}"
            )
            while True:
                try:
                    data, addr = sock.recvfrom(65535)
                except KeyboardInterrupt:
                    break
                self._handle_incoming(data, addr, sock)
        self.shutdown()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="NetProbe++ UDP impairment proxy (Phase 2)")
    p.add_argument("--listen-host", default="127.0.0.1", help="bind host for client-facing socket")
    p.add_argument("--listen-port", type=int, required=True, help="UDP port clients should use")
    p.add_argument("--target-host", default="127.0.0.1", help="real server host")
    p.add_argument("--target-port", type=int, required=True, help="real server UDP port")
    p.add_argument("--loss-rate", type=float, default=0.0, help="drop probability 0..1")
    p.add_argument("--delay-min", type=float, default=0.0, help="minimum one-way delay (ms)")
    p.add_argument("--delay-max", type=float, default=0.0, help="maximum one-way delay (ms)")
    p.add_argument("--dup-rate", type=float, default=0.0, help="duplicate scheduling probability 0..1")
    p.add_argument("--reorder-prob", type=float, default=0.0, help="pairwise reorder probability 0..1")
    p.add_argument(
        "--simulator",
        choices=("on", "off"),
        default="on",
        help="on applies impairment; off forwards immediately (passthrough)",
    )
    args = p.parse_args(argv)

    cfg = SimulatorConfig(
        loss_rate=args.loss_rate,
        delay_min_ms=args.delay_min,
        delay_max_ms=max(args.delay_min, args.delay_max),
        duplicate_rate=args.dup_rate,
        reorder_probability=args.reorder_prob,
        enabled=args.simulator == "on",
    )
    proxy = ImpairedUdpProxy(
        args.listen_host,
        args.listen_port,
        args.target_host,
        args.target_port,
        cfg,
    )
    try:
        proxy.serve_forever()
    finally:
        proxy.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
