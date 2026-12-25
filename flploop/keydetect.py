"""Estimate key from selected playlist notes and filename metadata."""
import math
import re
from pathlib import PureWindowsPath

from .classify import playlist_material
from .models import KeyEstimate, ProjectInfo

_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
_BASES = dict(zip("CDEFGAB", (0, 2, 4, 5, 7, 9, 11)))
_MODES = {"maj": "major", "major": "major", "min": "minor", "minor": "minor",
          "m": "minor", "dorian": "dorian", "phrygian": "phrygian",
          "mixolydian": "mixolydian", "lydian": "lydian", "locrian": "locrian"}
_FILENAME = re.compile(
    r"(?<![A-Za-z0-9])([A-Ga-g])([#♯b♭]|[ _-]?sharp|[ _-]?flat)?[ _-]*"
    r"(major|maj|minor|min|dorian|phrygian|mixolydian|lydian|locrian|m)(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_PROFILES = {
    "major": (6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88),
    "minor": (6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17),
}


def _standardize(profile):
    mean = sum(profile) / len(profile)
    centered = [value - mean for value in profile]
    norm = math.hypot(*centered)
    return [value / norm for value in centered] if norm else centered


def detect_key(project: ProjectInfo, channel_iids: set[int]) -> KeyEstimate:
    filename = PureWindowsPath(project.path).stem
    matches = list(_FILENAME.finditer(filename))
    if matches:
        root, accidental, suffix = matches[-1].groups()
        accidental = (accidental or "").lower().strip(" _-")
        shift = 1 if accidental in ("#", "♯", "sharp") else -1 if accidental else 0
        return KeyEstimate(_NAMES[(_BASES[root.upper()] + shift) % 12], _MODES[suffix.lower()],
                           0.98, "filename")

    played, _ = playlist_material(project)
    if not project.arrangements:
        for notes in project.notes.values():
            for note in notes:
                played.setdefault(note.channel, []).append(note)

    histogram = [0.0] * 12
    for iid in channel_iids:
        for note in played.get(iid, ()):
            if 0 <= note.key <= 127:
                beats = max(0.125, min(4, note.length / max(1, project.ppq)))
                histogram[note.key % 12] += beats**0.5 * (0.5 + min(127, max(0, note.velocity)) / 254)
    distinct = sum(weight > 0 for weight in histogram)
    if distinct < 2:
        return KeyEstimate("?", "unknown", 0.0)

    evidence = _standardize(histogram)
    candidates = []
    for mode, profile in _PROFILES.items():
        weights = _standardize(profile)
        for root in range(12):
            score = sum(evidence[(root + degree) % 12] * value for degree, value in enumerate(weights))
            candidates.append((score, root, mode))
    candidates.sort(reverse=True)
    score, root, mode = candidates[0]
    margin = score - candidates[1][0]
    confidence = min(0.94, max(0.20, 0.28 + 0.30 * score + 1.2 * margin))
    if distinct < 4:
        confidence = min(0.50, confidence)
    alternatives = [f"{_NAMES[tonic]} {candidate.title()}" for _, tonic, candidate in candidates[1:4]]
    return KeyEstimate(_NAMES[root], mode, confidence, alternatives=alternatives)
