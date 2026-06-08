"""
ACK interpretation helpers for Selective Repeat (SR).

Wire semantics (unchanged binary layout):

* ``ack_number`` is the highest contiguously received DATA sequence starting from
  ``0`` (inclusive), i.e. all ``0 .. ack_number`` are present on disk / accepted.
* ``sack_bitmap`` bit ``i`` set means sequence ``ack_number + 1 + i`` is also
  received (buffered out-of-order) while ``ack_number + 1`` may still be missing.

Special case ``ack_number == SEQ_ACK_NO_PREFIX``: no byte from seq ``0`` yet;
only selective bits are valid, where bit ``i`` means sequence ``1 + i`` is
buffered (covers up to seq ``64`` ahead of the missing prefix).
"""

from __future__ import annotations

from common.constants import SEQ_ACK_NO_PREFIX
from common.packet import AckPacket


def data_sequences_acknowledged(ack: AckPacket, *, total_data_packets: int) -> frozenset[int]:
    """
    Return the set of DATA sequence numbers (0 .. total_data_packets-1) implied
    by cumulative ``ack_number`` plus selective ``sack_bitmap``.
    """
    if total_data_packets <= 0:
        return frozenset()

    out: set[int] = set()
    if ack.ack_number == SEQ_ACK_NO_PREFIX:
        for i in range(64):
            if (ack.sack_bitmap >> i) & 1:
                seq = 1 + i
                if 0 <= seq < total_data_packets:
                    out.add(seq)
        return frozenset(out)

    last_cum = min(ack.ack_number, total_data_packets - 1)
    for seq in range(0, last_cum + 1):
        out.add(seq)
    for i in range(64):
        if (ack.sack_bitmap >> i) & 1:
            seq = ack.ack_number + 1 + i
            if 0 <= seq < total_data_packets:
                out.add(seq)
    return frozenset(out)


def build_sr_ack(
    rcv_base: int,
    buffered_seqs: set[int],
    *,
    total_data_packets: int,
) -> AckPacket:
    """
    Build an ACK for the current SR receiver state.

    ``rcv_base`` is the next in-order DATA sequence expected (0 .. total).
    ``buffered_seqs`` holds sequences ``> rcv_base`` already received and stored
    in the reorder buffer (not yet written because of the gap at ``rcv_base``).
    """
    if rcv_base < 0 or rcv_base > total_data_packets:
        raise ValueError("rcv_base out of range")

    if rcv_base == 0 and buffered_seqs:
        sack = 0
        for seq in buffered_seqs:
            if seq <= 0 or seq >= total_data_packets:
                continue
            i = seq - 1
            if 0 <= i < 64:
                sack |= 1 << i
        return AckPacket(ack_number=SEQ_ACK_NO_PREFIX, sack_bitmap=sack)

    ack_number = rcv_base - 1
    sack = 0
    for seq in buffered_seqs:
        if seq <= ack_number or seq >= total_data_packets:
            continue
        i = seq - ack_number - 1
        if 0 <= i < 64:
            sack |= 1 << i
    return AckPacket(ack_number=ack_number, sack_bitmap=sack)
