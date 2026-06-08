"""
Streamlit dashboard (Phase 6).

Run from the repository root::

    streamlit run dashboard/app.py

This UI is intentionally decoupled from the transfer binaries: it only reads
JSON artifacts under ``logs/`` (or uploaded files) and renders the same metric
fields produced by ``utils.metrics``.
"""

from __future__ import annotations

import json
from pathlib import Path

import streamlit as st


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _fmt_num(x: object) -> str:
    if x is None:
        return "—"
    if isinstance(x, bool):
        return "true" if x else "false"
    if isinstance(x, (int, float)):
        return f"{x:.6g}" if isinstance(x, float) else str(x)
    return str(x)


st.set_page_config(page_title="NetProbe++ Dashboard", layout="wide")
st.title("NetProbe++ — transfer analytics")

logs_dir = Path(st.sidebar.text_input("Logs directory", value="logs")).expanduser()
mode = st.sidebar.radio("Source", ("Browse logs", "Upload JSON"))

payload: dict | None = None

if mode == "Upload JSON":
    up = st.sidebar.file_uploader("JSON log", type=["json"])
    if up is not None:
        payload = json.loads(up.getvalue().decode("utf-8"))
else:
    if logs_dir.is_dir():
        files = sorted(logs_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        labels = [p.name for p in files]
        choice = st.sidebar.selectbox("Pick a log", labels) if labels else None
        if choice:
            payload = _load_json(logs_dir / choice)
    else:
        st.error("Logs directory does not exist yet. Run a transfer or upload a JSON log.")

if not payload:
    st.info("Load a ``transfer_*.json`` (client) or ``session_*.json`` (server) log to begin.")
    st.stop()

st.subheader(str(payload.get("filename") or payload.get("role") or "log"))

cols = st.columns(4)
keys_primary = [
    ("bytes / total_bytes", payload.get("bytes", payload.get("total_bytes"))),
    ("completion_time_s", payload.get("completion_time_s", payload.get("transfer_duration_s"))),
    ("goodput (B/s)", payload.get("goodput_bytes_per_s")),
    ("throughput (B/s)", payload.get("throughput_bytes_per_s")),
]
for (label, val), c in zip(keys_primary, cols):
    c.metric(label, _fmt_num(val))

cols2 = st.columns(4)
keys2 = [
    ("retransmissions", payload.get("retransmissions", payload.get("retransmissions_detected"))),
    ("timeouts", payload.get("timeouts")),
    ("duplicate_packets", payload.get("duplicate_packets")),
    ("rtt_avg_s", payload.get("rtt_avg_s")),
]
for (label, val), c in zip(keys2, cols2):
    c.metric(label, _fmt_num(val))

with st.expander("Raw JSON"):
    st.json(payload)
