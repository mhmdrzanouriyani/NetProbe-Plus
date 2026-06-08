"""
Binary packet codec for NetProbe++ reliable UDP transfer.

DATA:  type(1) | seq(4) | total_packets(4) | window_id(2) | payload_len(2)
       | checksum SHA-256(32) | payload

ACK:   type(1) | ack_number(4) | sack_bitmap(8) | checksum SHA-256(32)

Checksums cover all header fields that precede the checksum on the wire plus
payload (for DATA). The checksum field itself is zeroed during computation.
"""

from __future__ import annotations

import hashlib
import struct
from dataclasses import dataclass
from typing import Final

from common.constants import (
    ACK_HEADER_LEN,
    CHECKSUM_LEN,
    DATA_HEADER_LEN,
    PT_ACK,
    PT_DATA,
    PT_FIN,
    PT_METADATA,
    UINT8,
)

_DATA_PREFIX_FMT: Final = "!BIIHH"  # type, seq, total, window_id, payload_len
_ACK_PREFIX_FMT: Final = "!BIQ"  # type, ack_number, sack_bitmap as uint64


class PacketError(ValueError):
    """Malformed packet or checksum mismatch."""


def _sha256(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


@dataclass(frozen=True, slots=True)
class DataPacket:
    """Application DATA fragment."""

    sequence_number: int
    total_packets: int
    window_id: int
    payload: bytes

    packet_type: int = PT_DATA

    def encode(self) -> bytes:
        if not (0 <= self.sequence_number < 2**32):
            raise ValueError("sequence_number out of uint32 range")
        if not (0 <= self.total_packets < 2**32):
            raise ValueError("total_packets out of uint32 range")
        if not (0 <= self.window_id < 2**16):
            raise ValueError("window_id out of uint16 range")
        plen = len(self.payload)
        if plen > 0xFFFF:
            raise ValueError("payload too large for 16-bit length field")

        header_wo_checksum = struct.pack(
            _DATA_PREFIX_FMT,
            self.packet_type,
            self.sequence_number,
            self.total_packets,
            self.window_id,
            plen,
        )
        checksum_input = header_wo_checksum + self.payload
        digest = _sha256(checksum_input)
        return header_wo_checksum + digest + self.payload


@dataclass(frozen=True, slots=True)
class AckPacket:
    """ACK with cumulative ack_number and 64-bit selective ACK mask."""

    ack_number: int
    sack_bitmap: int  # bit i set => ack_number + 1 + i is selectively ACKed

    packet_type: int = PT_ACK

    def encode(self) -> bytes:
        if not (0 <= self.ack_number < 2**32):
            raise ValueError("ack_number out of uint32 range")
        if not (0 <= self.sack_bitmap < 2**64):
            raise ValueError("sack_bitmap out of uint64 range")

        header_wo_checksum = struct.pack(
            _ACK_PREFIX_FMT,
            self.packet_type,
            self.ack_number,
            self.sack_bitmap & 0xFFFFFFFFFFFFFFFF,
        )
        digest = _sha256(header_wo_checksum)
        return header_wo_checksum + digest


def decode_datagram(datagram: bytes) -> DataPacket | AckPacket:
    """
    Decode a UDP datagram into DataPacket or AckPacket.

    Raises PacketError if truncated, unknown type, or checksum fails.
    """
    if len(datagram) < UINT8:
        raise PacketError("empty datagram")

    ptype = datagram[0]
    if ptype == PT_DATA or ptype == PT_METADATA or ptype == PT_FIN:
        return _decode_data_like(datagram, ptype)
    if ptype == PT_ACK:
        return _decode_ack(datagram)
    raise PacketError(f"unknown packet type: {ptype:#x}")


def _decode_data_like(datagram: bytes, ptype: int) -> DataPacket:
    min_len = DATA_HEADER_LEN + CHECKSUM_LEN
    if len(datagram) < min_len:
        raise PacketError("truncated DATA/METADATA/FIN header")

    header = datagram[:DATA_HEADER_LEN]
    digest = datagram[DATA_HEADER_LEN : DATA_HEADER_LEN + CHECKSUM_LEN]
    payload = datagram[DATA_HEADER_LEN + CHECKSUM_LEN :]

    unpacked = struct.unpack(_DATA_PREFIX_FMT, header)
    _, seq, total, window_id, declared_len = unpacked

    if len(payload) != declared_len:
        raise PacketError(
            f"payload length mismatch: declared {declared_len}, actual {len(payload)}"
        )

    expected = _sha256(header + payload)
    if not _consteq(expected, digest):
        raise PacketError("DATA checksum mismatch")

    return DataPacket(
        sequence_number=seq,
        total_packets=total,
        window_id=window_id,
        payload=payload,
        packet_type=ptype,
    )


def _decode_ack(datagram: bytes) -> AckPacket:
    need = ACK_HEADER_LEN + CHECKSUM_LEN
    if len(datagram) != need:
        raise PacketError(f"ACK length invalid: got {len(datagram)}, want {need}")

    header = datagram[:ACK_HEADER_LEN]
    digest = datagram[ACK_HEADER_LEN:]
    _, ack_num, sack_u64 = struct.unpack(_ACK_PREFIX_FMT, header)
    expected = _sha256(header)
    if not _consteq(expected, digest):
        raise PacketError("ACK checksum mismatch")

    return AckPacket(ack_number=ack_num, sack_bitmap=sack_u64)


def _consteq(a: bytes, b: bytes) -> bool:
    if len(a) != len(b):
        return False
    result = 0
    for x, y in zip(a, b, strict=True):
        result |= x ^ y
    return result == 0
