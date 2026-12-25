"""Build temporary render variants of a project.

A variant keeps every plugin, preset, mixer and automation byte of the original and changes only:
  * which channels are enabled (the soloed instrument(s)),
  * the playlist of the chosen arrangement: the selected section moved to tick 0 and repeated once
    (so the second pass carries the first pass's tails, giving a seamless loop),
  * which arrangement is current,
  * optionally the "effects enabled" flag of the master or other inserts.
"""
from __future__ import annotations

import os
import struct
from dataclasses import dataclass, field
from pathlib import Path

from ..models import ProjectInfo, Section
from ..sample import relocate
from . import events as E
from .project import (ARR_CURRENT, ARR_NEW, CH_ENABLED, MUTED_FLAG, PATTERN_BASE, PLAYLIST, TRACKS,
                      UnsupportedProject, channel_events, split_records)

INSERT_FLAGS = 236
SAMPLE_PATH = 196
FLAG_EFFECTS_ENABLED = 1 << 2
SOUND_KINDS = {"instrument", "sampler", "audio_clip"}


@dataclass
class VariantResult:
    path: Path
    warnings: list[str] = field(default_factory=list)


def section_records(records: list[bytearray], start: int, length: int, ms_per_tick: float,
                    disabled_tracks: set[int], warnings: list[str],
                    automation_channels: set[int]) -> list[bytearray]:
    """Clips overlapping [start, start+length), trimmed and shifted to tick 0."""
    out = []
    for rec in records:
        position, _, item, clip_len, rvidx = struct.unpack_from("<IHHIH", rec, 0)
        flags = struct.unpack_from("<H", rec, 18)[0]
        if flags & MUTED_FLAG or (TRACKS - rvidx) in disabled_tracks:
            continue
        lo, hi = max(position, start), min(position + clip_len, start + length)
        if hi <= lo:
            continue
        new = bytearray(rec)
        cut_left, new_len = lo - position, hi - lo
        struct.pack_into("<I", new, 0, lo - start)
        struct.pack_into("<I", new, 8, new_len)
        if item >= PATTERN_BASE:
            new_off = max(struct.unpack_from("<i", rec, 24)[0], 0) + cut_left
            struct.pack_into("<ii", new, 24, new_off, new_off + new_len)
        elif cut_left or new_len != clip_len:
            if item in automation_channels:
                warnings.append("an automation clip crosses the section boundary and was trimmed")
            new_off = max(struct.unpack_from("<f", rec, 24)[0], 0.0) + cut_left * ms_per_tick
            struct.pack_into("<ff", new, 24, new_off, new_off + new_len * ms_per_tick)
        out.append(new)
    return out


def build_variant(source: str | Path, dest: str | Path, info: ProjectInfo, section: Section,
                  solo: set[int], dry_inserts: set[int] = frozenset(),
                  repeat_short: bool = False) -> VariantResult:
    source, dest = Path(source), Path(dest)
    if source.resolve() == dest.resolve():
        raise ValueError("a variant must never be written over its source")
    header, events = E.read(source)
    warnings: list[str] = []
    length = section.bars * info.ticks_per_bar
    ms_per_tick = 60000.0 / info.tempo / info.ppq
    sound = {c.iid for c in info.channels if c.kind in SOUND_KINDS}
    automation = {c.iid for c in info.channels if c.kind == "automation"}
    arrangement = next(a for a in info.arrangements if a.iid == section.arrangement)
    disabled_tracks = {c.track for c in arrangement.clips if not c.track_enabled}

    # 1. channel enable flags
    seen: set[int] = set()
    for iid, e in channel_events(events):
        if e.id == CH_ENABLED and iid in sound and iid not in seen:
            seen.add(iid)
            e.data = bytes([1 if iid in solo else 0])
    missing = sound - seen
    if missing:
        raise UnsupportedProject(f"channels without an enable flag: {sorted(missing)}")

    # 2. playlist of the chosen arrangement
    arr_id, playlist, n_arr = 0, None, len(info.arrangements)
    for e in events:
        if e.id == ARR_NEW:
            arr_id = e.value
        elif e.id == PLAYLIST and arr_id == section.arrangement:
            playlist = e
    if playlist is None:
        raise UnsupportedProject("chosen arrangement has no playlist data")
    records = split_records(playlist.data)
    first = section_records(records, section.start_tick, length, ms_per_tick, disabled_tracks, warnings, automation)
    if not first:
        raise UnsupportedProject("the selected section contains no clips")
    if repeat_short and max(c.position + c.length for c in arrangement.clips) < length:
        first = _tile(first, length, info.ticks_per_bar)
    second = [bytearray(r) for r in first]
    for r in second:
        struct.pack_into("<I", r, 0, struct.unpack_from("<I", r, 0)[0] + length)
    clips = first + second
    anchor = _anchor(records, info, solo, 2 * length)
    if anchor is None:
        warnings.append("no silent anchor clip available; the final tail may be shorter")
    else:
        clips.append(anchor)
    clips.sort(key=lambda r: struct.unpack_from("<I", r, 0)[0])
    playlist.data = b"".join(bytes(r) for r in clips)
    playlist.raw_length = b""

    # 3. current arrangement (the id also occurs elsewhere with unrelated large values)
    candidates = [e for e in events if e.id == ARR_CURRENT and e.value < n_arr]
    if candidates:
        candidates[-1].data = section.arrangement.to_bytes(2, "little")
    elif n_arr > 1:
        raise UnsupportedProject("cannot select the arrangement to render")

    # 4. samples whose drive letter has changed: point the copy at where they are now, or FL plays silence
    for e in events:
        if e.id == SAMPLE_PATH:
            text = e.data.decode("utf-16-le", errors="ignore").rstrip("\0")
            moved = relocate(os.path.expandvars(text))
            if moved:
                e.data, e.raw_length = (moved + "\0").encode("utf-16-le"), b""
                warnings.append(f"samples saved on {text[:2].upper()} were read from {moved[:2].upper()}")

    # 5. effect bypass
    if dry_inserts:
        index = 0
        for e in events:
            if e.id == INSERT_FLAGS:
                if index in dry_inserts and len(e.data) >= 8:
                    data = bytearray(e.data)
                    struct.pack_into("<I", data, 4, struct.unpack_from("<I", data, 4)[0] & ~FLAG_EFFECTS_ENABLED)
                    e.data = bytes(data)
                index += 1

    dest.parent.mkdir(parents=True, exist_ok=True)
    with open(dest, "xb") as fh:  # exclusive: can never write through an existing file or hard link
        fh.write(E.serialize(header, events))
    return VariantResult(dest, list(dict.fromkeys(warnings)))


def _tile(records: list[bytearray], length: int, bar: int) -> list[bytearray]:
    """Repeat a project that is shorter than the section until the section is full."""
    end = max(struct.unpack_from("<I", r, 0)[0] + struct.unpack_from("<I", r, 8)[0] for r in records)
    period = -(-end // bar) * bar
    out = []
    for offset in range(0, length, period):
        for rec in records:
            position = struct.unpack_from("<I", rec, 0)[0] + offset
            size = struct.unpack_from("<I", rec, 8)[0]
            if position >= length:
                continue
            new = bytearray(rec)
            struct.pack_into("<I", new, 0, position)
            if position + size > length:  # trim the last repeat at the section boundary
                struct.pack_into("<I", new, 8, length - position)
                if struct.unpack_from("<H", new, 6)[0] >= PATTERN_BASE:
                    start = max(struct.unpack_from("<i", new, 24)[0], 0)
                    struct.pack_into("<ii", new, 24, start, start + length - position)
            out.append(new)
    return out


def _anchor(records: list[bytearray], info: ProjectInfo, solo: set[int], position: int) -> bytearray | None:
    """A one-bar clip of a disabled channel's pattern, placed after pass two so FL renders its full length."""
    for rec in records:
        item = struct.unpack_from("<H", rec, 6)[0]
        if item < PATTERN_BASE:
            continue
        notes = info.notes.get(item - PATTERN_BASE, [])
        if not any(n.channel in solo for n in notes):
            new = bytearray(rec)
            struct.pack_into("<I", new, 0, position)
            struct.pack_into("<I", new, 8, info.ticks_per_bar)
            struct.pack_into("<H", new, 18, struct.unpack_from("<H", new, 18)[0] & ~MUTED_FLAG)
            struct.pack_into("<ii", new, 24, 0, info.ticks_per_bar)
            return new
    return None
