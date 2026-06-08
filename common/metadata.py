"""Filename and size bootstrap payload for PT_METADATA packets."""

from __future__ import annotations

import struct
from dataclasses import dataclass

_META_SIZE_FMT = "!Q"  # file size in bytes (big-endian)
_SHA256_DIGEST_LEN = 32


@dataclass(frozen=True, slots=True)
class FileMetadata:
    filename: str
    file_size: int
    file_hash: str | None = None  # SHA-256 hex digest (64 chars) when present on wire


def encode_file_metadata(
    filename: str,
    file_size: int,
    *,
    file_hash: str | None = None,
) -> bytes:
    raw_name = filename.encode("utf-8")
    if b"\x00" in raw_name:
        raise ValueError("filename must not contain NUL")
    if file_size < 0 or file_size > 2**64 - 1:
        raise ValueError("file_size out of range")
    base = raw_name + b"\x00" + struct.pack(_META_SIZE_FMT, file_size)
    if file_hash is None:
        return base
    h = file_hash.strip()
    if len(h) != 64 or any(c not in "0123456789abcdefABCDEF" for c in h):
        raise ValueError("file_hash must be a 64-character hex SHA-256 digest")
    return base + bytes.fromhex(h)


def decode_file_metadata(payload: bytes) -> FileMetadata:
    nul = payload.find(b"\x00")
    if nul < 0:
        raise ValueError("metadata missing filename terminator")
    name_bytes = payload[:nul]
    rest = payload[nul + 1 :]
    need = struct.calcsize(_META_SIZE_FMT)
    if len(rest) == need:
        (size,) = struct.unpack(_META_SIZE_FMT, rest)
        return FileMetadata(filename=name_bytes.decode("utf-8"), file_size=int(size), file_hash=None)
    if len(rest) == need + _SHA256_DIGEST_LEN:
        size_bytes, digest = rest[:need], rest[need:]
        (size,) = struct.unpack(_META_SIZE_FMT, size_bytes)
        return FileMetadata(
            filename=name_bytes.decode("utf-8"),
            file_size=int(size),
            file_hash=digest.hex(),
        )
    raise ValueError("metadata size field invalid")
