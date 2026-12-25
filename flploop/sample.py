"""Look inside audio clips: consolidated melody stems live on the playlist as audio, with no notes to read."""
from __future__ import annotations

import os
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
import soundfile as sf

SILENCE = 0.003  # about -50 dBFS
MAX_SECONDS = 600


_drives: dict[str, tuple[float, bool]] = {}


def isfile(path: str | Path) -> bool:
    """os.path.isfile that does not keep probing a drive with no disk: each probe can stall for half a second."""
    text = str(path)
    if len(text) > 1 and text[1] == ":":
        letter, now = text[0].upper(), time.monotonic()
        checked, ready = _drives.get(letter, (-60.0, False))
        if now - checked >= 60.0:
            ready = os.path.isdir(letter + ":\\")
            _drives[letter] = now, ready
        if not ready:
            return False
    return os.path.isfile(text)


def relocate(text: str) -> str | None:
    """The same file on another drive, for a path whose drive letter has changed since the project was saved."""
    if len(text) < 3 or text[1:3] != ":\\" or isfile(text):
        return None
    for drive in os.listdrives():
        candidate = drive[0] + text[1:]
        if drive[0].lower() != text[0].lower() and isfile(candidate):
            return candidate
    return None


def resolve(sample_path: str | None, project_path: str, fl_dir: Path | None = None) -> Path | None:
    """The file an FL sample reference points at, or None if it cannot be found."""
    if not sample_path:
        return None
    text = os.path.expandvars(sample_path)
    documents = [Path.home() / "Documents", Path.home() / "OneDrive" / "Documents"]
    roots = {"%flstudiouserdata%": [d / "Image-Line" / "FL Studio" for d in documents]}
    if fl_dir:
        roots["%flstudiofactorydata%"] = [fl_dir]
    head, _, rest = text.partition("\\")
    if head.lower() in roots:
        candidates = [root / rest for root in roots[head.lower()]]
    else:
        candidates = [Path(text), Path(project_path).parent / text]
    # os.path.isfile, not Path.is_file: the latter raises for a drive with no disk in it (WinError 1005)
    found = next((c for c in candidates if isfile(c)), None)
    if found is None and (moved := relocate(text)):
        return Path(moved)
    return found


@dataclass(frozen=True)
class Profile:
    seconds: float
    tonal: float  # share of sounding frames that are pitched rather than noise
    pitch_classes: int  # distinct dominant notes
    low: float  # share of energy under 150 Hz (bass / 808 territory)

    @property
    def verdict(self) -> str:
        """"melody", "percussion" or "uncertain"."""
        if self.tonal < 0.25:
            return "percussion"
        if self.tonal >= 0.6 and self.pitch_classes >= 3 and self.low < 0.8:
            return "melody"
        return "uncertain"


@lru_cache(maxsize=256)
def _mono(path: str, mtime: float) -> tuple[np.ndarray, int]:
    with sf.SoundFile(path) as source:
        rate = source.samplerate
        data = source.read(min(source.frames, rate * MAX_SECONDS), dtype="float32", always_2d=True)
    return data.mean(axis=1), rate


def load_mono(path: Path) -> tuple[np.ndarray, int] | None:
    try:
        return _mono(str(path), path.stat().st_mtime)
    except (OSError, RuntimeError):  # unreadable or a format libsndfile does not know
        return None


def profile(path: Path) -> Profile | None:
    loaded = load_mono(path)
    if loaded is None:
        return None
    audio, rate = loaded
    size, hop = 8192, 4096
    if len(audio) < size:
        return None
    frequencies = np.fft.rfftfreq(size, 1 / rate)
    band = (frequencies >= 80) & (frequencies <= 8000)
    window = np.hanning(size).astype(np.float32)
    sounding = tonal = 0
    low = total = 0.0
    classes: dict[int, int] = {}
    for start in range(0, len(audio) - size + 1, hop):
        frame = audio[start:start + size]
        if np.abs(frame).max() < SILENCE:
            continue
        power = np.abs(np.fft.rfft(frame * window)) ** 2
        sounding += 1
        low += float(power[frequencies < 150].sum())
        total += float(power.sum())
        mid = power[band]
        # pitched sound keeps most of its energy in a few spectral peaks; noise and drums spread it out
        if np.partition(mid, -60)[-60:].sum() > 0.7 * (mid.sum() + 1e-20):
            tonal += 1
            note = int(round(12 * np.log2(float(frequencies[band][int(mid.argmax())]) / 440.0))) % 12
            classes[note] = classes.get(note, 0) + 1
    if not sounding:
        return Profile(len(audio) / rate, 0.0, 0, 0.0)
    common = sum(1 for count in classes.values() if count >= max(2, 0.03 * sounding))
    return Profile(len(audio) / rate, tonal / sounding, common, low / (total + 1e-20))


def sounding_spans(path: Path, position: int, length: int, offset_ms: float,
                   seconds_per_tick: float, step: int) -> list[tuple[int, int]] | None:
    """Tick ranges of a playlist audio clip that actually make sound (step-sized resolution)."""
    loaded = load_mono(path)
    if loaded is None:
        return None
    audio, rate = loaded
    spans: list[tuple[int, int]] = []
    for tick in range(position, position + length, step):
        end = min(tick + step, position + length)
        a = int((max(offset_ms, 0.0) / 1000 + (tick - position) * seconds_per_tick) * rate)
        b = int((max(offset_ms, 0.0) / 1000 + (end - position) * seconds_per_tick) * rate)
        if a < len(audio) and b > a and np.abs(audio[a:b]).max() >= SILENCE:
            if spans and spans[-1][1] == tick:
                spans[-1] = (spans[-1][0], end)
            else:
                spans.append((tick, end))
    return spans
