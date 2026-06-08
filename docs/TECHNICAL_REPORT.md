# NetProbe++ — Technical Report

## 1. Cover page

**Project:** NetProbe++ — Reliable UDP file transfer with measurement and impairment tools  
**Course:** [Course code / name]  
**Authors:** [Student names]  
**Institution:** [University, department]  
**Date:** June 2026  
**Code repository:** [Git link or submission folder]

---

## 2. Abstract

We built NetProbe++, a UDP-based file transfer system with a custom binary protocol, acknowledgements, timeouts, retransmissions, and SHA-256 integrity checking. The baseline mode is stop-and-wait. We also implemented a sliding-window selective-repeat mode for the DATA phase. Because UDP does not give us controlled failure modes, we added a separate UDP proxy that can drop, delay, duplicate, and lightly reorder datagrams without changing the on-wire layout. We log each run as JSON on the client and server, append rows to a CSV metrics file, run a few automated sweeps (chunk size, timeout, loss), generate plots with matplotlib, and provide a small Streamlit dashboard to inspect logs. This report describes what we actually implemented, how the pieces fit together, and what we would improve if we had more time. Numerical results in the tables are left as placeholders where we expect you to paste measurements from your own runs.

---

## 3. Introduction

The assignment pushed us toward understanding why TCP exists: if you start from UDP, you quickly discover that packets can vanish, arrive late, or show up more than once. We were asked to implement reliable transfer anyway, but without pulling in a full TCP stack. Our approach was to define a tight binary format, implement a sender and receiver in Python, and then stress the design with a simulator and simple experiments.

We chose Python because the team already knew it and because the course emphasised protocol behaviour over raw performance. The code is split into small modules (`common`, `client`, `server`, `simulator`, `utils`, `experiments`, `analysis`, `dashboard`) so we could test the codec separately from the socket loop.

---

## 4. Problem definition

**Goal.** Transfer a file from a sender to a receiver over UDP such that the reconstructed file matches the original with high confidence, even when the network misbehaves.

**Constraints we imposed on ourselves.**

- Custom framing on top of UDP; no TLS and no off-the-shelf reliable UDP library for the core logic.
- A single-threaded receiver loop on the server side (simple state machine), and a sender that either blocks per packet (stop-and-wait) or pipelines DATA packets (sliding window).
- Integrity: at minimum detect corruption; we also send a SHA-256 digest of the whole file in metadata so the server can delete obviously wrong outputs.
- Observability: JSON logs suitable for a short report and a quick UI.

**Non-goals.** We are not trying to beat TCP on a LAN. We are not handling NAT traversal, congestion control, or fairness across flows. The simulator tracks one active client address at a time, which is enough for coursework demos but not for production.

---

## 5. System architecture

Figure 1 shows the logical layout. The client and server speak the same codec (`common/packet.py`, `common/metadata.py`). Optional middle box: `simulator/proxy.py`, a UDP relay that schedules `sendto` calls on a timer thread so delay does not block the receive loop.

**Client.** Reads the whole file into memory (acceptable for our test sizes), chunks it, sends `PT_METADATA`, then DATA packets, then `PT_FIN`. Waits for ACKs. In stop-and-wait each wire packet is acknowledged before the next goes out. In sliding mode we keep a window of in-flight DATA sequence numbers and parse cumulative + selective ACKs.

**Server.** Binds a UDP port. After metadata it opens the output file and enters either strict in-order mode (stop-and-wait companion) or selective-repeat mode with an out-of-order buffer. On FIN it closes the file, checks the hash if present, and writes a session JSON log.

**Metrics.** `utils/metrics.py` defines a `TransferMetrics` dataclass and helpers to merge client and server JSON. Experiments call into `experiments/orchestrator.py`, which spawns subprocesses and picks the newest log files after each run so we do not accidentally read an old transfer.

**Analysis and dashboard.** `analysis/generate_plots.py` reads CSVs under `experiments/results/`. `dashboard/app.py` is Streamlit and only reads JSON; it does not hook into the transfer path.

---

## 6. Protocol design

### 6.1 DATA-like packets (metadata, data, FIN)

Layout (big-endian integers):

| Field | Size | Notes |
|-------|------|--------|
| `packet_type` | 1 byte | `0x00` metadata, `0x01` data, `0x03` FIN |
| `sequence_number` | 4 bytes | Chunk index; `0xFFFFFFFF` reserved for metadata exchange |
| `total_packets` | 4 bytes | Number of DATA chunks |
| `window_id` | 2 bytes | Logical window id; we mostly used `0` in our tests |
| `payload_length` | 2 bytes | Payload byte length |
| `checksum` | 32 bytes | SHA-256 over header fields before checksum plus payload |
| `payload` | variable | Raw bytes |

The checksum field is computed with the usual trick: hash header+payload bytes that appear on the wire before the digest.

### 6.2 ACK packets

| Field | Size | Notes |
|-------|------|--------|
| `packet_type` | 1 byte | `0x02` |
| `ack_number` | 4 bytes | Cumulative / control semantics (see SR section) |
| `sack_bitmap` | 8 bytes | 64 selective bits |
| `checksum` | 32 bytes | SHA-256 over preceding ACK header bytes |

### 6.3 Metadata payload

UTF-8 filename, NUL terminator, 64-bit file size, optional 32-byte raw SHA-256 digest of the entire file. The server rejects impossible metadata rather than guessing.

### 6.4 SR-only ACK sentinel

When the receiver has not yet accepted sequence `0` but already buffered higher chunks, we cannot encode “highest contiguous” as `rcv_base - 1` without uint32 wrap issues. We reserved `SEQ_ACK_NO_PREFIX = 0xFFFFFFFE` for ACKs only. DATA/FIN never use that value as a sequence index in realistic file sizes. This is a compromise we documented in README and code comments.

---

## 7. Reliable transfer mechanism

**Stop-and-wait.** After each send the client sets a deadline and loops on `recvfrom` until either a matching `AckPacket` arrives or the socket times out. On timeout we increment a counter and retry up to `max_retries`. We also collect RTT samples as `monotonic()` delta from `sendto` to successful ACK for that packet.

**Duplicate handling on the server (stop-and-wait mode).** If `seq < expected`, we treat it as a duplicate, bump duplicate counters, and still send an ACK so the sender can exit its wait loop.

**Windows quirks.** On ICMP port unreachable, Windows can surface `WSAECONNRESET` on `recvfrom`. We disable `SIO_UDP_CONNRESET` where available and treat that error like “no datagram yet” in the receive loop.

**Integrity.** After FIN the server recomputes SHA-256 on the written file and compares to metadata. Mismatch deletes the file and logs failure. That is harsh but it avoids silently handing someone a broken file.

---

## 8. Sliding window and selective repeat

We kept metadata and FIN on stop-and-wait because it reduced edge cases while we were still debugging SR for DATA.

**Sender (sliding).** We maintain `in_flight` keyed by sequence, a set of acked sequences, and `next_seq` for the next chunk we are allowed to send under the window limit. Incoming ACKs are decoded with `common/ack_utils.py` into the set of DATA sequences they confirm. Retransmission strategy is intentionally simple: if the receive loop times out without a useful ACK, we retransmit all in-flight packets that exceeded the per-packet timeout. That is not optimal bandwidth-wise, but it behaved predictably during testing.

**Receiver (sliding).** We keep `rcv_base` (next in-order sequence) and a dict buffer for out-of-order payloads. On each relevant DATA event we emit an ACK built from `build_sr_ack`. Duplicates update duplicate counters and still produce an ACK so the sender’s state converges.

**Mode flag.** Both sides expose `--mode stopwait` or `--mode sliding`. If you mix modes, things will look broken; we did not add auto-negotiation.

---

## 9. Network simulator

The simulator is not inline in the client or server. It is a separate process that binds `listen_port`, receives datagrams from the client, and forwards to `target_host:target_port`. Replies from the server go back through the same impairment logic toward the remembered client address.

**Loss.** Bernoulli drop per scheduled forward when enabled.

**Delay.** Uniform random delay in `[delay_min, delay_max]` milliseconds implemented with a priority queue and a background worker thread so the main thread can keep calling `recvfrom`.

**Duplication.** With probability `dup_rate` we schedule a second identical `sendto` later.

**Reordering.** When `reorder_prob > 0`, we buffer two datagrams per direction and sometimes swap the order before they enter the delay/loss pipeline. Trade-off: an odd last datagram can wait until another packet arrives. We accepted that for coursework scope.

**Toggle.** `--simulator on|off` disables impairment without tearing down the process.

---

## 10. Metrics collection

**Client JSON** includes retransmissions, timeouts, `wire_sends` (how many times we actually called `sendto`), chunk size, timeout setting, mode, optional RTT list, and monotonic start/end timestamps.

**Server JSON** includes duplicate packet counts, total payload bytes written, duplicate payload bytes observed, goodput and throughput computed over the session interval, and integrity outcome.

**CSV.** `append_metrics_csv_row` rewrites `metrics_history.csv` with a union of all column names seen so far. That is a bit heavy-handed but it stopped us from breaking the header every time we added a field.

**Merged metrics.** `merge_client_server_logs` prefers server-side duration and throughput/goodput when present, and pulls RTT averages from the client side.

---

## 11. Experimental setup

We ship three sweeps in `experiments/run_experiments.py`:

1. **Packet size:** chunk sizes 512, 1024, 2048, 4096 bytes; default timeout; no simulator unless loss parameters trigger it.
2. **Timeout:** 0.5, 1, 2, 5 seconds per-packet timeout; fixed chunk size 1024; no loss.
3. **Loss:** nominal loss rates 0%, 5%, 10%, 20% through the simulator; chunk size 1024; timeout 2 s.

The orchestrator allocates free local ports, starts the server subprocess, optionally starts the simulator when loss/delay/dup/reorder is non-zero, runs the client, waits briefly, then terminates child processes. It compares log filenames before and after the run so it does not grab stale JSON.

**Environment notes.** Results depend on the machine load, Windows timer resolution, and whether antivirus scans Python repeatedly. We ran our own numbers on a lab laptop but we are not publishing those here as universal truth; paste yours into the tables below.

---

## 12. Results

We reserved space for numbers from repeated runs (mean ± spread if you have multiple trials). Replace the placeholders before submission if your instructor wants real data.

### Table 1 — Packet size sweep

| Chunk size (bytes) | Throughput [Experiment Result Placeholder] | Goodput [Experiment Result Placeholder] | Completion time (s) [Experiment Result Placeholder] | Retrans. rate [Experiment Result Placeholder] |
|-------------------|---------------------------------------------|----------------------------------------|------------------------------------------------------|-----------------------------------------------|
| 512 | | | | |
| 1024 | | | | |
| 2048 | | | | |
| 4096 | | | | |

*Where to get numbers:* run `python -m experiments packet-size`, open `experiments/results/experiment_packet_sizes.csv`, copy merged columns (`throughput_bytes_per_s`, `goodput_bytes_per_s`, `completion_time_s`, `retransmission_rate`).

### Table 2 — Timeout sweep

| Timeout (s) | Completion time (s) [Experiment Result Placeholder] | Retransmissions [Experiment Result Placeholder] | Avg RTT (ms) [Experiment Result Placeholder] |
|------------|------------------------------------------------------|-----------------------------------------------|---------------------------------------------|
| 0.5 | | | |
| 1.0 | | | |
| 2.0 | | | |
| 5.0 | | | |

*Note:* very aggressive timeouts on a quiet loopback path may barely change anything; the interesting part shows up once you add loss or load.

### Table 3 — Loss sweep (via simulator)

| Configured loss | Throughput [Experiment Result Placeholder] | Retrans. rate [Experiment Result Placeholder] | Timeouts [Experiment Result Placeholder] |
|----------------|---------------------------------------------|-----------------------------------------------|------------------------------------------|
| 0% | | | |
| 5% | | | |
| 10% | | | |
| 20% | | | |

*Caveat:* the simulator’s loss is applied on both directions in our design, so ACK loss also shows up as client-side timeouts and retransmissions. That is closer to a bad link than “only data loss”.

---

## 13. Technical analysis

**Why stop-and-wait first.** It let us validate the codec and ACK matching with minimal moving parts. Most of our early bugs were off-by-one sequence assumptions and forgetting to update counters on duplicate ACK paths.

**Why SR second.** Once the protocol worked, stop-and-wait wasted RTT on every chunk. Sliding window improves completion time on lossy or high-latency paths if tuned sensibly. Our SR retransmit-all-expired strategy is easy to reason about but can over-fill the network under high loss; a production design would track per-sequence timers more carefully.

**Simulator placement.** Keeping impairment outside the sender avoided “cheating” by having the client know which packets were dropped. Downside: the simulator only remembers one client peer; a second client would confuse it.

**Metrics definitions.** Throughput counts duplicate payload bytes the server saw; goodput counts unique file bytes written per second. That matches what you expect when retransmissions carry the same application data again.

**CSV rewrite approach.** Simplifies schema evolution for a small project; would not scale to millions of rows.

---

## 14. Challenges encountered

- **Windows UDP resets** when nothing listens on the port — we had to special-case error 10054 in receive loops.
- **Picking the right log file after automated runs** — we initially read “latest in folder” and sometimes grabbed an old transfer; the snapshot set comparison fixed that.
- **ACK semantics under reorder** — we briefly considered overloading `0xFFFFFFFF` before we added the SR-only ACK sentinel; the sentinel is ugly but explicit.
- **Simulator reorder buffer** — pairwise reordering is easy to explain in a report but it is not a perfect model of wide-area reordering.

---

## 15. Future improvements

- Per-sequence RTO based on smoothed RTT instead of a single user-supplied timeout.
- Multi-client simulator with a small session table keyed by source port.
- Partial file memory mapping for very large inputs instead of reading everything into RAM.
- CI that runs a tiny transfer on loopback in GitHub Actions (UDP in CI can be flaky, so we did not spend time on that).

---

## 16. Conclusion

NetProbe++ does what we set out to do: move a file over UDP with our own reliability layer, measure it, and stress it. The codebase is not industrial grade, but it is readable and matches the report. The important part for us was seeing how small protocol decisions (ACK shape, buffer policy, where you compute hashes) show up immediately in logs once you add loss.

---

## Appendix: References and source pointers

- Source: `client/client.py`, `server/server.py`, `common/packet.py`, `simulator/proxy.py`, `utils/metrics.py`, `experiments/orchestrator.py`
- User-facing docs: `README.md`
- This file: `docs/TECHNICAL_REPORT.md`

---

*End of report (~8–12 pages when printed from Markdown; page count depends on font, margins, and whether code blocks are included.)*
