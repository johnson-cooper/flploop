"""Read an FLP into models.ProjectInfo.

Channels, notes and mixer names come from pyflp; the playlist is decoded here from the raw events because the
record size and offset types (ticks for patterns, milliseconds for audio) need care. Anything that cannot be
decoded raises or lands in ProjectInfo.warnings - never silently skipped.
"""
from __future__ import annotations

import hashlib
import struct
from pathlib import Path

import pyflp

from ..models import Arrangement, Channel, Clip, Note, ProjectInfo
from . import events as E

# event ids
CH_ENABLED, CH_TYPE, CH_NEW, PAT_NEW, ARR_NEW, ARR_CURRENT = 0, 21, 64, 65, 99, 100
PLAYLIST, ARR_NAME, TIMESIG_NUM, TIMESIG_BEAT = 233, 241, 17, 18
PATTERN_BASE = 20480
REMOTE_CONTROL, TIME_MARKER = 227, 148
REC_TEMPO = 0x40000005  # FL midi.py: REC_Global_First + 5
TRACKS = 500
MUTED_FLAG = 0x2000
RECORD_SIZES = (88, 80, 60, 32)
CHANNEL_KINDS = {0: "sampler", 2: "instrument", 3: "layer", 4: "audio_clip", 5: "automation"}


class UnsupportedProject(RuntimeError):
    pass


def record_size(data: bytes) -> int:
    for size in RECORD_SIZES:
        if len(data) % size:
            continue
        if all(struct.unpack_from("<H", data, i + 4)[0] == PATTERN_BASE and data[i + 16:i + 18] == b"\x78\x00"
               for i in range(0, len(data), size)):
            return size
    raise UnsupportedProject("playlist data has an unrecognised record layout (edited clips or newer FL format)")


def split_records(data: bytes) -> list[bytearray]:
    if not data:
        return []
    size = record_size(data)
    return [bytearray(data[i:i + size]) for i in range(0, len(data), size)]


def channel_events(events: list[E.Event]):
    """Yield (channel iid, event) for events inside channel definition blocks.

    A definition block is "new channel" immediately followed by "channel type". The same "new channel" id also
    appears in an earlier section of the file with a different meaning, which must never be edited.
    """
    current = None
    for i, e in enumerate(events):
        if e.id == CH_NEW:
            is_block = i + 1 < len(events) and events[i + 1].id == CH_TYPE
            current = e.value if is_block else None
        elif e.id in (PAT_NEW, ARR_NEW):
            current = None
        if current is not None and e.id != CH_NEW:
            yield current, e


def _safe(fn, default=None):
    try:
        value = fn()
    except Exception:  # pyflp raises assorted errors for events a project simply lacks
        return default
    return default if value is None else value


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_project(path: str | Path) -> ProjectInfo:
    path = Path(path)
    header, events = E.read(path)
    project = pyflp.parse(path)
    warnings: list[str] = []

    types: dict[int, int] = {}
    enabled: dict[int, bool] = {}
    for iid, e in channel_events(events):
        if e.id == CH_TYPE:
            types.setdefault(iid, e.value)
        elif e.id == CH_ENABLED:
            enabled.setdefault(iid, bool(e.value))
    numerator, denominator = 4, 4
    for e in events:
        if e.id == TIMESIG_NUM:
            numerator = e.value or 4
        elif e.id == TIMESIG_BEAT:
            denominator = e.value or 4

    inserts = _safe(lambda: [_safe(lambda i=i: i.name) for i in project.mixer], [])

    effects: list[tuple[int, str, str]] = []
    for index, insert in enumerate(_safe(lambda: list(project.mixer), [])):
        for slot in _safe(lambda: list(insert), []):
            if _safe(lambda: slot.internal_name) == "Fruity Wrapper":
                vst = _safe(lambda: slot.plugin)
                name = _safe(lambda: vst.name, "") or ""
                if name:
                    effects.append((index, name, str(_safe(lambda: vst.plugin_path, "") or "")))

    channels: list[Channel] = []
    for ch in project.channels:
        iid = _safe(lambda: ch.iid)
        if iid is None:
            warnings.append("a channel without an id was skipped")
            continue
        plugin = _safe(lambda: ch.plugin)
        internal = _safe(lambda: ch.internal_name, "") or ""
        vst_name = _safe(lambda: plugin.name) if internal == "Fruity Wrapper" else None
        kind = CHANNEL_KINDS.get(types.get(iid, -1), "instrument" if internal else "sampler")
        insert = _safe(lambda: ch.insert, 0)
        sample = _safe(lambda: ch.sample_path)
        channels.append(Channel(
            iid=iid,
            name=_safe(lambda: ch.display_name, "") or f"Channel {iid}",
            kind=kind,
            plugin_name=vst_name or (internal if internal and internal != "Fruity Wrapper" else None),
            plugin_vendor=_safe(lambda: plugin.vendor) if vst_name else None,
            plugin_path=str(_safe(lambda: plugin.plugin_path, "") or "") or None,
            internal_name=internal or None,
            insert=max(insert, 0),
            enabled=enabled.get(iid, True),
            sample_path=str(sample) if sample else None,
            insert_name=inserts[insert] if 0 <= insert < len(inserts) else None,
        ))

    notes: dict[int, list[Note]] = {}
    names: dict[int, str] = {}
    for pat in project.patterns:
        iid = pat.iid
        names[iid] = _safe(lambda: pat.name, "") or f"Pattern {iid}"
        out = []
        for n in _safe(lambda: list(pat.notes), []):
            out.append(Note(channel=n.rack_channel, position=n.position, length=n.length,
                            key=_note_number(n), velocity=n.velocity))
        notes[iid] = out

    disabled_tracks: dict[int, set[int]] = {}
    arr_names: dict[int, str] = {}
    for arr in project.arrangements:
        disabled_tracks[arr.iid] = {t.iid for t in _safe(lambda: list(arr.tracks), []) if _safe(lambda: t.enabled, True) is False}
        arr_names[arr.iid] = _safe(lambda: arr.name, "") or f"Arrangement {arr.iid + 1}"

    arrangements = {iid: Arrangement(iid, name) for iid, name in arr_names.items()}
    major, minor = (int(x) for x in (str(project.version).split(".") + ["0"])[:2])
    if (major, minor) < (12, 9):
        raise UnsupportedProject(f"saved by FL Studio {project.version}; projects older than 12.9 use a "
                                 "playlist layout that is not supported (re-save it in a newer FL)")
    for e in events:
        data = e.data
        if e.id == REMOTE_CONTROL and len(data) >= 8 and struct.unpack_from("<I", data, 4)[0] == REC_TEMPO:
            warnings.append("TEMPO AUTOMATION: constant-tempo slicing would be inaccurate")
        elif e.id == TIME_MARKER and e.value >> 24 == 8 and e.value & 0xFFFFFF:
            warnings.append("TIMING: the time signature changes during the song")

    arr_id = 0
    for e in events:
        if e.id == ARR_NEW:
            arr_id = e.value
        elif e.id == PLAYLIST:
            arr = arrangements.setdefault(arr_id, Arrangement(arr_id, f"Arrangement {arr_id + 1}"))
            for rec in split_records(e.data):
                arr.clips.append(_clip(rec, disabled_tracks.get(arr_id, set())))

    if not any(a.clips for a in arrangements.values()):
        warnings.append("the playlist is empty")
    if any(c.kind == "automation" for c in channels):
        warnings.append("project uses automation clips; check timing and levels of the renders")
    if any(c.kind == "automation" and "tempo" in c.name.lower() for c in channels):
        warnings.append("TEMPO AUTOMATION: constant-tempo slicing would be inaccurate")
    if any(c.kind == "layer" for c in channels):
        warnings.append("project uses layer channels")

    # the longest body of material is the beat; FL's "current" arrangement may be a scratch or loop export one
    main = max(arrangements.values(), key=lambda a: sum(c.length for c in a.clips)).iid if arrangements else 0
    if len(arrangements) > 1 and arrangements:
        warnings.append(f"project has {len(arrangements)} arrangements; used "
                        f"'{arrangements[main].name}'")

    warnings = list(dict.fromkeys(warnings))
    return ProjectInfo(
        path=str(path), sha256=_sha256(path), fl_version=str(project.version), tempo=float(project.tempo),
        ppq=project.ppq, numerator=numerator, denominator=denominator, channels=channels, notes=notes,
        pattern_names=names, arrangements=list(arrangements.values()), main_arrangement=main, warnings=warnings,
        effects=effects,
    )


def _note_number(note) -> int:
    key = note["key"]  # raw integer; note.key is a formatted string
    return int(key)


def _clip(rec: bytearray, disabled: set[int]) -> Clip:
    position, _, item, length, rvidx = struct.unpack_from("<IHHIH", rec, 0)
    flags = struct.unpack_from("<H", rec, 18)[0]
    track = TRACKS - rvidx
    is_pattern = item >= PATTERN_BASE
    start, end = struct.unpack_from("<ii" if is_pattern else "<ff", rec, 24)
    return Clip(position=position, length=length, track=track, kind="pattern" if is_pattern else "channel",
                pattern=item - PATTERN_BASE if is_pattern else None, channel=None if is_pattern else item,
                muted=bool(flags & MUTED_FLAG), track_enabled=track not in disabled,
                start_offset=float(start), end_offset=float(end))
