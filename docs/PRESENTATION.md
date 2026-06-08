# NetProbe++ — presentation (max 3 slides, ~5 minutes)

Paste into PowerPoint / Google Slides / LaTeX beamer as needed. One slide per section below.

---

## Slide 1 — Project overview

**Title:** NetProbe++ — reliable file transfer over UDP

**Bullets (on slide):**

- Built a custom binary protocol on top of UDP: metadata, data chunks, ACKs, FIN.
- Stop-and-wait by default; optional sliding window + selective repeat for data.
- SHA-256 on each datagram + optional full-file hash at the receiver.
- Extra tooling: UDP impairment proxy, JSON/CSV logs, scripted experiments, matplotlib figures, small Streamlit dashboard.

**Presenter notes (say it roughly like this, not word-perfect):**

So we had this networking project where raw UDP is obviously not enough to send a file and trust it. We implemented our own framing and acknowledgements instead of just calling TCP, because the point was to see how reliability actually works.

The sender splits the file, sends a metadata packet first so the receiver knows the name and size and hash, then data, then a FIN. The receiver writes to disk and checks the hash at the end. If something is wrong it deletes the output — harsh but at least you do not get a silent corruption.

On top of the baseline stop-and-wait mode we added a sliding window version for the data phase only, because stop-and-wait is easy to debug but slow when RTT matters.

We also wrote a small UDP “middlebox” that can drop, delay, duplicate, or swap packets, plus a few automated runs and plots so we are not just claiming it works on loopback.

If anyone asks “why Python”: faster iteration for a course timeline, and the bottlenecks we cared about were RTT and loss behaviour, not squeezing microseconds out of C.

---

## Slide 2 — Architecture and protocol

**Title:** Architecture + wire format (high level)

**Diagram idea (simple boxes on slide):**

`Client —UDP—> [Simulator optional] —UDP—> Server`  
Shared codec: `common/packet.py`

**Bullets:**

- DATA-like packets: type, seq, totals, window id, length, SHA-256, payload.
- ACK: ack number + 64-bit selective bitmap + checksum.
- Simulator is a separate process: same bytes, impairment applied on forward and return paths.
- Logs: client `transfer_*.json`, server `session_*.json`, optional merged CSV rows.

**Presenter notes:**

Architecture-wise we kept the protocol in `common` so the client and server literally encode and decode the same structs. That saved us from drifting copies of the layout.

The simulator sits between the endpoints. Client connects to the simulator port, simulator forwards to the real server port. ACKs go back through the same box so loss is not “one way only”, which is more realistic even if it makes debugging noisier.

On the wire, every data-like packet carries a SHA over header plus payload so random bit flips do not silently pass. ACKs have their own checksum too.

For selective repeat we had to think a bit harder about what `ack_number` means together with the bitmap — we wrote small helpers so the sender maps an ACK to a set of sequence numbers instead of guessing in three different places.

If someone asks about the SR sentinel value: we reserved one extra ACK pattern for the weird case where chunk zero has not arrived yet but higher chunks already showed up due to reordering. It is documented in the repo; it is not a “second metadata magic byte”, it is only for ACKs.

---

## Slide 3 — Results and conclusion

**Title:** What we measured + what we learned

**Bullets (on slide):**

- Experiments: chunk size sweep, timeout sweep, loss sweep (CSV under `experiments/results/`).
- Plots: throughput / goodput / completion vs settings; see `analysis/plots/` after running the plot script.
- Takeaway: reliability is mostly state machines + logs; loss breaks naive assumptions fast.

**Table on slide (optional, small):**

| Study | What we varied | What we looked at |
|-------|----------------|-------------------|
| 1 | Chunk size | Throughput, goodput, time, retrans rate |
| 2 | Timeout | Completion, RTT-related behaviour |
| 3 | Simulated loss | Retransmissions, timeouts |

**Presenter notes:**

For results we automated three sweeps so we are not cherry-picking one lucky run. Chunk size changes how many headers you pay per file. Timeout changes how quickly you give up and retry — on a clean loopback it is boring, but once the simulator drops packets you immediately see timeouts and retransmissions move.

We left placeholder tables in the written report on purpose: the numbers depend on the laptop, background processes, even whether Wi-Fi is noisy. For the defence we will paste our actual CSV rows or show one plot PNG and explain the trend instead of pretending we have datacenter-grade statistics.

Big picture: the project worked, but it also showed why TCP is a whole separate career. We did not implement congestion control, we did not prove correctness formally, and our SR retransmit policy is conservative. Still, end-to-end, we could move a file, detect corruption, and explain every counter in the JSON logs.

If there is time at the end: happy to demo live — server, optional simulator with a little loss, client, then open the Streamlit page and point at the newest log.

---

## Timing cheat sheet (~5 minutes)

- Slide 1: ~1:30  
- Slide 2: ~2:00  
- Slide 3: ~1:30  
- Buffer / questions: ~1:00  

Adjust if your instructor wants more demo and fewer bullets.
