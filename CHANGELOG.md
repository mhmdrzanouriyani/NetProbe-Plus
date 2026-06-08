# Changelog

All notable changes to NetProbe++ are recorded here. The project follows
course phases rather than semantic versioning.

---

## Phase 6 — Dashboard & GitHub cleanup (June 2026)

- Added Streamlit dashboard (`dashboard/app.py`) for browsing and uploading JSON logs.
- Moved `ArqMode` type alias and `safe_log_stem` helper to shared modules (`common/constants.py`, `utils/metrics.py`) to eliminate code duplication between client and server.
- Added `main()` wrapper to `server/server.py` for consistency with the client CLI.
- Cleaned repository: removed committed `__pycache__` folders, runtime logs, and large test binaries.
- Added `.gitignore`, `LICENSE` (MIT), `CONTRIBUTING.md`, and this file.
- Rewrote `README.md` with bilingual (English / Turkish) content and ASCII diagrams.

## Phase 5 — Analysis module (May 2026)

- Added `analysis/generate_plots.py` using Matplotlib to produce PNG charts from experiment CSVs.
- Charts cover: throughput vs packet size, goodput vs packet size, completion time vs packet size, completion time vs loss rate, and retransmission rate vs loss rate.

## Phase 4 — Experiment framework (May 2026)

- Added `experiments/orchestrator.py`: spawns server, optional simulator, and client as subprocesses; merges newest JSON logs; writes consolidated CSV rows.
- Added three experiment suites: packet-size sweep, timeout sweep, loss-rate sweep.
- Added `experiments/run_experiments.py` CLI (`python -m experiments all/packet-size/timeout/loss`).

## Phase 3 — Metrics & logging (April 2026)

- Added `utils/metrics.py`: `TransferMetrics` dataclass, client/server log parsers, merge helper, CSV appender.
- Client writes `transfer_*.json` and appends to `metrics_history.csv` after each session.
- Server writes `session_*.json` and appends to `metrics_history.csv` after each session.

## Phase 2 — Network simulator (April 2026)

- Added `simulator/proxy.py`: UDP impairment proxy with configurable loss, delay, duplication, and reordering.
- Proxy uses a priority-queue delivery thread so delayed packets do not block the recv loop.
- Client and server wire format unchanged; simulator operates on raw datagrams.

## Phase 1 — Core protocol (March/April 2026)

- Designed binary protocol: `PT_METADATA`, `PT_DATA`, `PT_ACK`, `PT_FIN` packet types.
- Implemented stop-and-wait ARQ with retransmission and timeout.
- Added SHA-256 checksum on every datagram (header + payload for DATA; header-only for ACK).
- Added SHA-256 full-file integrity check: sender embeds digest in metadata, server verifies on FIN.
- Implemented Selective Repeat sliding window for the DATA phase.
- Added 64-bit SACK bitmap in ACK packets for out-of-order buffering feedback.
- Duplicate detection on both stop-and-wait and SR paths.
