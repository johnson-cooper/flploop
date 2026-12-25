"""Lossless FLP event stream reader/writer.

An FLP is an "FLhd" header chunk plus an "FLdt" chunk of TLV events. The event id decides the payload size:
0-63 one byte, 64-127 two, 128-191 four, 192-255 a varint length followed by that many bytes.
Unknown events are carried through untouched, so editing a copy never loses information.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


class FlpFormatError(ValueError):
    pass


@dataclass
class Event:
    id: int
    data: bytes
    raw_length: bytes = b""  # original varint bytes, kept so untouched events stay byte-identical

    def encode(self) -> bytes:
        if self.id < 192:
            return bytes([self.id]) + self.data
        length = self.raw_length
        if not length or _read_varint(length, 0)[0] != len(self.data):
            length = _write_varint(len(self.data))
        return bytes([self.id]) + length + self.data

    @property
    def value(self) -> int:
        return int.from_bytes(self.data, "little")


def _read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    result = shift = 0
    while True:
        if pos >= len(buf):
            raise FlpFormatError("truncated length")
        byte = buf[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, pos
        shift += 7


def _write_varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte, value = value & 0x7F, value >> 7
        out.append(byte | (0x80 if value else 0))
        if not value:
            return bytes(out)


def parse(blob: bytes) -> tuple[bytes, list[Event]]:
    """Return (header chunk bytes, events)."""
    if blob[:4] != b"FLhd":
        raise FlpFormatError("not an FLP file")
    start = 8 + int.from_bytes(blob[4:8], "little")
    if blob[start:start + 4] != b"FLdt":
        raise FlpFormatError("missing FLdt chunk")
    size = int.from_bytes(blob[start + 4:start + 8], "little")
    pos, end = start + 8, start + 8 + size
    if end != len(blob):
        raise FlpFormatError("data chunk size does not match file size (truncated or corrupt project)")
    events: list[Event] = []
    while pos < end:
        event_id = blob[pos]
        pos += 1
        raw = b""
        if event_id < 64:
            n = 1
        elif event_id < 128:
            n = 2
        elif event_id < 192:
            n = 4
        else:
            n, after = _read_varint(blob, pos)
            raw, pos = blob[pos:after], after
        if pos + n > end:
            raise FlpFormatError("truncated event")
        events.append(Event(event_id, blob[pos:pos + n], raw))
        pos += n
    return blob[:start], events


def serialize(header: bytes, events: list[Event]) -> bytes:
    body = b"".join(e.encode() for e in events)
    return header + b"FLdt" + len(body).to_bytes(4, "little") + body


def read(path: str | Path) -> tuple[bytes, list[Event]]:
    with open(path, "rb") as fh:  # read-only by construction
        return parse(fh.read())
