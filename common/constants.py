"""
NetProbe++ shared protocol constants.

All multi-byte fields on the wire use network (big-endian) order.
"""

from __future__ import annotations

from typing import Literal

# --- Packet types (1 byte) ---
PT_METADATA = 0x00  # filename + file size (bootstrap before DATA stream)
PT_DATA = 0x01
PT_ACK = 0x02
PT_FIN = 0x03  # sender finished; receiver may flush and close

# --- Layout sizes ---
UINT8 = 1
UINT16 = 2
UINT32 = 4
SEQ_NUM_LEN = UINT32
TOTAL_PKTS_LEN = UINT32
WINDOW_ID_LEN = UINT16
PAYLOAD_LEN_FIELD = UINT16
SACK_BITMAP_LEN = 8  # 64-bit selective ACK mask (bits = ack_number+1 .. ack_number+64)

# SHA-256 digest length on the wire
CHECKSUM_LEN = 32

# DATA fixed header (before checksum): type + seq + total + window_id + payload_len
DATA_HEADER_LEN = UINT8 + SEQ_NUM_LEN + TOTAL_PKTS_LEN + WINDOW_ID_LEN + PAYLOAD_LEN_FIELD

# ACK fixed part before checksum: type + ack_number + sack_bitmap
ACK_HEADER_LEN = UINT8 + SEQ_NUM_LEN + SACK_BITMAP_LEN

# Sentinel sequence for METADATA exchange (not a DATA index)
SEQ_METADATA = 0xFFFFFFFF

# SR-only ACK sentinel: no contiguous prefix from seq 0 yet; SACK bit i => seq (1 + i) received.
# Not used as a valid DATA/FIN sequence number for realistic file sizes.
SEQ_ACK_NO_PREFIX = 0xFFFFFFFE

# Reasonable defaults for later sliding-window experiments
DEFAULT_CHUNK_SIZE = 1024
DEFAULT_SOCKET_TIMEOUT_S = 2.0
MAX_UDP_PAYLOAD = 65507  # IPv4 theoretical max; stay well below in practice

# Selective repeat default window (DATA packets in flight)
DEFAULT_SLIDING_WINDOW = 8

# ARQ mode identifier used by both client and server CLIs
ArqMode = Literal["stopwait", "sliding"]
