# Project Structure

This document explains the role of each directory and file in the repository.
It is meant to help a reader (professor, reviewer, or future contributor) navigate
the codebase without having to read every file first.

---

## Module map

```
netprobe_plus/
│
├── common/                   Shared protocol definitions used by all other modules
│   ├── constants.py          Wire constants: packet type IDs, field sizes, defaults, ArqMode
│   ├── packet.py             Binary codec: DataPacket, AckPacket, decode_datagram
│   ├── metadata.py           FileMetadata encode/decode for PT_METADATA payload
│   └── ack_utils.py          Selective Repeat ACK interpretation helpers
│
├── client/
│   └── client.py             UDP sender: stop-and-wait and sliding-window paths, CLI
│
├── server/
│   └── server.py             UDP receiver: stop-and-wait and SR state machine, CLI
│
├── simulator/
│   ├── config.py             SimulatorConfig dataclass (loss, delay, dup, reorder params)
│   └── proxy.py              ImpairedUdpProxy: recv loop + background scheduler thread
│
├── utils/
│   └── metrics.py            TransferMetrics dataclass, client/server log parsers,
│                             merge helper, CSV appender, safe_log_stem utility
│
├── experiments/
│   ├── orchestrator.py       Subprocess-based experiment runner, log merger
│   └── run_experiments.py    CLI wrapper (python -m experiments ...)
│
├── analysis/
│   └── generate_plots.py     Reads experiment CSVs, writes Matplotlib PNGs
│
├── dashboard/
│   └── app.py                Streamlit page: load/upload JSON logs, metric cards
│
├── docs/
│   ├── TECHNICAL_REPORT.md   Full protocol specification and implementation notes
│   └── PRESENTATION.md       Slide outline and talking points
│
├── test_files/
│   └── sample.txt            45-byte text file for quick manual tests
│
├── logs/                     Runtime output directory (gitignored; only .gitkeep committed)
├── received/                 Server output directory (gitignored; only .gitkeep committed)
├── experiments/results/      Experiment CSV output (gitignored; only .gitkeep committed)
└── analysis/plots/           PNG output (gitignored; only .gitkeep committed)
```

---

## Data flow

```
1. Client reads file → chunks into 1KB (default) payloads
2. Client sends PT_METADATA → Server opens output file
3. Client sends PT_DATA packets (stop-and-wait or SR window)
4. Server writes chunks in order, sends ACKs with SACK bitmap
5. Client sends PT_FIN → Server closes file, verifies SHA-256
6. Both sides write JSON logs → appended to metrics_history.csv
```

With the simulator in the path, steps 2–5 pass through the proxy which may drop,
delay, duplicate, or reorder individual datagrams before forwarding.

---

## Import relationships

```
client.client   ──▶  common.{constants, packet, metadata, ack_utils}
                ──▶  utils.metrics

server.server   ──▶  common.{constants, packet, metadata, ack_utils}
                ──▶  utils.metrics

simulator.proxy ──▶  simulator.config
                     (no common imports; operates on raw bytes)

experiments.orchestrator ──▶ utils.metrics

analysis.generate_plots  ──▶ (stdlib csv, pathlib, matplotlib only)

dashboard.app            ──▶ (stdlib json, pathlib + streamlit only)
```

The simulator deliberately does not import `common` — it treats everything as
opaque bytes. This was an intentional design choice so impairment behaviour is
independent of protocol changes.
