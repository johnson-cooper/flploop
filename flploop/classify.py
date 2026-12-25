"""Use active playlist context to distinguish melodies from other sounds."""
from __future__ import annotations

import os
import re
from collections import Counter, defaultdict
from pathlib import Path, PureWindowsPath
from statistics import median

from .models import Channel, Instrument, Melodic, Note, PluginRecord, ProjectInfo
from .plugins import display_name, match_plugin
from .sample import profile, resolve, sounding_spans

_PERCUSSION = {
    "808", "909", "kick", "kicks", "snare", "snares", "clap", "claps", "hat", "hats",
    "hihat", "hihats", "hh", "oh", "cymbal", "cymbals", "drum", "drums", "perc",
    "percussion", "rim", "rimshot", "tom", "shaker", "tambourine", "crash", "cowbell",
}
_TAG = {"tag", "tags", "producertag", "watermark"}
_DRUM_GENERATORS = {"fpc", "drumaxx", "drumpad", "bassdrum", "battery", "battery4", "addictivedrums2"}
_FX = {
    "sfx", "fx", "fxx", "foley", "riser", "risr", "transition", "transitions", "sweep", "impact",
    "downlifter", "uplifter", "laugh", "laughter",
}
_ROLES = (
    ("lead", {"lead", "leads"}),
    ("pad", {"pad", "pads", "ambient"}),
    ("keys", {"key", "keys", "piano", "organ", "rhodes", "wurlitzer", "epiano"}),
    ("bass", {"bass", "subbass"}),
    ("pluck", {"pluck", "plucks", "bell", "bells", "mallet"}),
    ("strings", {"strings", "violin", "cello", "guitar", "harp"}),
    ("vocal", {"vocal", "vocals", "vox", "choir", "acapella", "acappella"}),
    ("melody", {"melody", "melodies", "melodic", "chord", "chords", "arp", "arpeggio", "synth"}),
)


# names that say "this is a played instrument" (vocals are left out: an fx kit's screams are effects)
_INSTRUMENT_WORDS = set().union(*(words for role, words in _ROLES if role != "vocal"))


def _tokens(text: str) -> set[str]:
    words = set(re.findall(r"[^\W_]+", text.casefold()))
    if re.search(r"(?<!\w)hi[\W_]+hat", text, re.IGNORECASE):
        words.add("hihat")
    if re.search(r"(?<!\w)808(?=[a-z])", text, re.IGNORECASE):
        words.add("808")
    return words


def override_key(channel: Channel) -> str:
    name = " ".join(channel.name.casefold().split())
    if channel.sample_path:
        identity = PureWindowsPath(channel.sample_path).name.casefold()
    else:
        identity = re.sub(r"[\W_]+", "", display_name(channel).casefold())
    return f"{channel.kind}:{identity}:{name}"


def playlist_material(project: ProjectInfo) -> tuple[dict[int, list[Note]], set[int]]:
    """Notes and direct audio clips appearing on active tracks of the main arrangement."""
    arrangement = next((item for item in project.arrangements if item.iid == project.main_arrangement), None)
    notes: dict[int, list[Note]] = defaultdict(list)
    direct: set[int] = set()
    seen = set()
    for clip in arrangement.clips if arrangement else ():
        if clip.muted or not clip.track_enabled or clip.length <= 0:
            continue
        if clip.kind == "channel" and clip.channel is not None:
            direct.add(clip.channel)
        if clip.kind != "pattern" or clip.pattern is None:
            continue
        start = max(0, clip.start_offset)
        end = start + clip.length
        if clip.end_offset >= 0:
            end = min(end, clip.end_offset)
        for index, note in enumerate(project.notes.get(clip.pattern, ())):
            identity = clip.pattern, index
            if identity not in seen and note.position < end and note.position + max(1, note.length) > start:
                notes[note.channel].append(note)
                seen.add(identity)
    return notes, direct


def _evidence(channel: Channel, notes: list[Note], direct: bool, record: PluginRecord | None):
    sample = PureWindowsPath(channel.sample_path or "")
    name = _tokens(channel.name) | _tokens(channel.insert_name or "") | _tokens(sample.stem)
    folders = set().union(*(_tokens(folder) for folder in sample.parts[-3:-1]))
    for vocabulary, role, reason in (
        (_TAG, "tag", "Producer tag name"),
        (_PERCUSSION, "drum", "Drum or 808 name"),
        (_FX, "fx", "Sound effect name"),
    ):
        if match := vocabulary & name:
            return role, -5, [f"{reason} ({', '.join(sorted(match))})"]
    # "LEAD - x" or "PAD - x" inside an "fx kit" is still an instrument: only its own folder can overrule that,
    # not the name of the whole kit further up
    if name & _INSTRUMENT_WORDS:
        folders = _tokens(sample.parts[-2]) if len(sample.parts) > 1 else set()
    for vocabulary, role in ((_TAG, "tag"), (_PERCUSSION, "drum"), (_FX, "fx")):
        if match := vocabulary & folders:
            return role, -3, [f"Sample folder suggests {role} ({', '.join(sorted(match))})"]

    role = next((role for role, words in _ROLES if words & name), "melody")
    score, reasons = 0, []
    if role != "melody" or (_ROLES[-1][1] & name):
        score += 3
        reasons.append(f"Name suggests {role}")
    if "loop" in name and channel.sample_path:
        score += 1
        reasons.append("Sample is named as a loop")
    if record and record.kind == "effect":
        return "fx", -5, ["Plugin database identifies an effect"]
    identity = re.sub(r"[\W_]+", "", display_name(channel).casefold())
    if identity in _DRUM_GENERATORS or (record and _tokens(record.category or "") & _PERCUSSION):
        if score < 3:
            return "drum", -3, ["Plugin is designed for percussion"]
        score -= 2
        reasons.append("Plugin is designed for percussion")
    elif channel.kind == "instrument":
        score += 2 if record and record.kind == "instrument" else 1
        reasons.append("Channel hosts a generator")

    pitches = Counter(note.key for note in notes)
    durations = [note.length for note in notes]
    if durations:
        typical_length = median(durations)
        if len(pitches) >= 3 and typical_length > 0:
            score += 3
            reasons.append(f"Played notes use {len(pitches)} pitches")
        elif len(pitches) >= 2 and typical_length > 0:
            score += 2
            reasons.append("Played notes change pitch")
        if typical_length > 0:
            score += 1
            reasons.append("Piano-roll notes have duration")
        elif len(pitches) <= 1:
            score -= 3
            reasons.append("Single-pitch step-sequencer hits")
    elif direct:
        reasons.append("Audio appears directly on the playlist")

    if score <= -2 and role == "melody":
        role = "drum"
    return role, score, reasons


MIN_AUDIO_BARS = 8
_MELODY_WORDS = set().union(*(words for _, words in _ROLES)) | {"mel", "mels", "synth", "arps"}


def _audio_evidence(project: ProjectInfo, channel: Channel, instrument_words: set[str]):
    """(score, reasons) for audio on the playlist, e.g. a consolidated stem.

    Deliberately strict: it counts only when it is at least eight bars long and obviously a melody.
    """
    arrangement = next(a for a in project.arrangements if a.iid == project.main_arrangement)
    clips = [c for c in arrangement.clips
             if c.channel == channel.iid and not c.muted and c.track_enabled]
    bar = project.ticks_per_bar
    longest = max((c.length for c in clips), default=0)
    if longest < MIN_AUDIO_BARS * bar - project.ppq // 4:
        return -3, [f"Audio clip is shorter than {MIN_AUDIO_BARS} bars"]
    path = resolve(channel.sample_path, project.path)
    sound = profile(path) if path else None
    if sound is None:
        return 0, ["Long audio clip, but its sample could not be read"]
    seconds_per_tick = 60.0 / project.tempo / project.ppq
    heard = max(sum(b - a for a, b in sounding_spans(path, c.position, c.length, c.start_offset,
                                                      seconds_per_tick, project.ppq) or [])
                for c in clips)
    if heard < MIN_AUDIO_BARS * bar // 2:
        return -3, ["Long audio clip is mostly silent"]
    words = _tokens(channel.name) | _tokens(PureWindowsPath(channel.sample_path).stem)
    named = words & (_MELODY_WORDS | instrument_words)
    from_kit = any("drum" in part.casefold() or "kit" in part.casefold()
                   for part in PureWindowsPath(channel.sample_path).parts[:-1])
    facts = f"{sound.tonal:.0%} pitched, {sound.pitch_classes} notes"
    if named and sound.low < 0.8:
        return 5, [f"Long audio clip named like a melody ({', '.join(sorted(named))}); {facts}"]
    if sound.verdict == "melody" and not from_kit:
        return 5, [f"Long audio clip that is clearly pitched ({facts})"]
    if sound.verdict == "percussion" or from_kit:
        return -3, [f"Audio does not sound like a melody ({facts}{', from a drum kit' if from_kit else ''})"]
    return 0, [f"Long audio clip, not obviously a melody ({facts}); tick it to include it"]


def classify(project: ProjectInfo, plugins: list[PluginRecord], overrides: dict[str, str]) -> list[Instrument]:
    played, direct = playlist_material(project)
    instruments = []
    # a consolidated stem is often named after the synth or part it came from
    instrument_words: set[str] = set()
    for channel in project.channels:
        if channel.kind == "instrument":
            instrument_words |= {w for w in _tokens(display_name(channel)) if len(w) > 3}
    melodic = {Melodic.CONFIRMED_MELODY, Melodic.PROBABLE_MELODY}
    for channel in project.channels:
        if channel.kind == "automation":
            continue
        plugin = display_name(channel)
        record = match_plugin(channel, plugins)
        used = channel.iid in played or channel.iid in direct
        role, score, reasons = _evidence(channel, played.get(channel.iid, []), channel.iid in direct, record)
        audio_clip = channel.iid in direct and not played.get(channel.iid)
        if audio_clip and score > -3:  # names already identify drums, tags and effects
            score, reasons = _audio_evidence(project, channel, instrument_words)
            role = "melody" if role == "drum" else role
        if not reasons:
            reasons.append("No strong melodic or percussive evidence")
        status, confidence = (
            (Melodic.CONFIRMED_MELODY, 0.93) if score >= 5 else
            (Melodic.PROBABLE_MELODY, 0.75) if score >= 3 else
            (Melodic.CONFIRMED_PERCUSSION, 0.96) if score <= -5 else
            (Melodic.PROBABLE_PERCUSSION, 0.78) if score <= -2 else
            (Melodic.UNCERTAIN, 0.45)
        )
        if channel.kind == "layer":
            reasons.append("Layer controller has no audio output of its own")
        if not channel.enabled:
            reasons.append("Channel is disabled")
        if not used:
            reasons.append("No active clips or notes in the main arrangement")
        override = overrides.get(override_key(channel))
        if override is not None:
            try:
                status = Melodic(override)
            except ValueError:
                reasons.append("Saved classification override is invalid")
            else:
                confidence = 1.0
                reasons.append("Saved classification override")

        include = channel.enabled and used and channel.kind != "layer" and status in melodic
        if record:
            installed = record.available
        elif channel.plugin_path:
            installed = os.path.exists(channel.plugin_path)
        else:
            installed = None
        label = channel.name.strip()
        if not label or re.sub(r"[\W_]+", "", label.casefold()) == re.sub(r"[\W_]+", "", plugin.casefold()):
            label = plugin
        # "Serum 2 #4" says nothing about the part, so describe it: "Serum 2 - Lead"
        if re.fullmatch(rf"{re.escape(plugin)}(\s*#\d+)?", label, re.IGNORECASE):
            label = f"{plugin} - {role.title()}"

        if audio_clip:
            plugin = label = channel.name.strip() or "Audio"

        instruments.append(Instrument(
            channel.iid, label, plugin, role, status, confidence, reasons, include, installed
        ))
    return instruments
