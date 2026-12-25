"""Sample-accurate loop extraction and assembly."""
from pathlib import Path

import numpy as np
import soundfile as sf

from .models import AudioSpec, Segment


def bar_frames(bars: float, tempo: float, numerator: int, denominator: int, sample_rate: int) -> int:
    return round(bars * numerator * 4 / denominator * 60 / tempo * sample_rate)


def load(path: Path) -> tuple[np.ndarray, int]:
    samples, rate = sf.read(path, dtype="float32", always_2d=True)
    if samples.shape[1] == 1:
        samples = np.repeat(samples, 2, axis=1)
    if samples.shape[1] != 2:
        raise ValueError(f"{path}: expected mono or stereo audio")
    return samples, rate


def _read_frames(source: sf.SoundFile, start: int, frames: int) -> np.ndarray:
    source.seek(min(start, len(source)))
    samples = source.read(frames, dtype="float32", always_2d=True, fill_value=0)
    return np.repeat(samples, 2, axis=1) if source.channels == 1 else samples


def _check_source(source: sf.SoundFile, path: Path, spec: AudioSpec) -> None:
    if source.samplerate != spec.sample_rate:
        raise ValueError(f"{path}: expected {spec.sample_rate} Hz, found {source.samplerate} Hz")
    if source.channels not in (1, 2):
        raise ValueError(f"{path}: expected mono or stereo audio")


def _output(out: Path, spec: AudioSpec) -> sf.SoundFile:
    return sf.SoundFile(out, mode="w", samplerate=spec.sample_rate, channels=2,
                        subtype=spec.subtype, format=spec.container)


def extract_loop(render: Path, out: Path, frames: int, spec: AudioSpec, tail_mode: str) -> None:
    if frames < 0 or tail_mode not in ("cut", "wrap"):
        raise ValueError("Expected nonnegative frames and cut or wrap tail mode")
    if Path(render).resolve() == Path(out).resolve():
        raise ValueError("Output must differ from the render")
    with sf.SoundFile(render) as source:
        _check_source(source, render, spec)
        samples = _read_frames(source, frames if tail_mode == "wrap" else 0, frames)
    with _output(out, spec) as target:
        target.write(samples)


def _declick(samples: np.ndarray, rate: int) -> np.ndarray:
    """Very short edge fades so a note cut at a section edge does not click into the silence.

    Applied to the combined file only; individual stems stay untouched so they loop seamlessly.
    """
    samples = np.array(samples, dtype=np.float32)
    fade_in, fade_out = min(len(samples), rate // 1000), min(len(samples), rate * 3 // 1000)
    if fade_in:
        samples[:fade_in] *= np.linspace(0.0, 1.0, fade_in, endpoint=False, dtype=np.float32)[:, None]
    if fade_out:
        samples[-fade_out:] *= np.linspace(1.0, 0.0, fade_out, dtype=np.float32)[:, None]
    return samples


def build_combined(parts, out, spec, tempo, numerator, denominator, music_bars,
                   silence_bars, trailing_silence) -> list[Segment]:
    parts = list(parts)
    if music_bars < 0 or silence_bars < 0:
        raise ValueError("Bar counts must be nonnegative")
    for _, _, path in parts:
        if Path(path).resolve() == Path(out).resolve():
            raise ValueError("Combined output must differ from its inputs")
        with sf.SoundFile(path) as source:
            _check_source(source, path, spec)

    segments = []
    bars = cursor = 0
    with _output(out, spec) as target:
        for index, (label, kind, path) in enumerate(parts):
            start = cursor
            bars += music_bars
            cursor = bar_frames(bars, tempo, numerator, denominator, spec.sample_rate)
            frames = cursor - start
            with sf.SoundFile(path) as source:
                target.write(_declick(_read_frames(source, 0, frames), spec.sample_rate))
            segments.append(Segment(label, kind, start, frames))

            if silence_bars and (index < len(parts) - 1 or trailing_silence):
                start = cursor
                bars += silence_bars
                cursor = bar_frames(bars, tempo, numerator, denominator, spec.sample_rate)
                frames = cursor - start
                for offset in range(0, frames, 65536):
                    target.write(np.zeros((min(65536, frames - offset), 2), dtype=np.float32))
                segments.append(Segment("Silence", "silence", start, frames))
    return segments


def export_mp3(source: Path, out: Path) -> None:
    """320 kbps constant bitrate copy. MP3 pads the start and end, so it is never the sample-accurate master."""
    samples, rate = load(source)
    if rate not in (32000, 44100, 48000):
        raise ValueError(f"MP3 supports 32, 44.1 or 48 kHz, not {rate} Hz")
    out.parent.mkdir(parents=True, exist_ok=True)
    with sf.SoundFile(out, mode="w", samplerate=rate, channels=2, format="MP3", subtype="MPEG_LAYER_III",
                      compression_level=0.0, bitrate_mode="CONSTANT") as target:
        target.write(np.clip(samples, -1.0, 1.0))


def validate(combined: Path, stems: list[Path], segments: list[Segment], spec: AudioSpec) -> dict:
    errors, warnings = [], []
    stats = {"combined": {}, "stems": {}}
    seen_stems = []
    expected_frames = sum(segment.frames for segment in segments)

    def inspect(path, expected, metrics):
        try:
            header = sf.info(path)
            if (header.samplerate, header.channels, header.subtype, header.format) != (
                spec.sample_rate, 2, spec.subtype, spec.container
            ):
                errors.append(f"{path.name}: unexpected audio format, rate, subtype or channels")
            if expected is not None and header.frames != expected:
                errors.append(f"{path.name}: expected {expected} frames, found {header.frames}")
            samples, _ = load(path)
        except (OSError, ValueError, sf.SoundFileError) as exc:
            errors.append(f"{path.name}: {exc}")
            return None
        if not np.isfinite(samples).all():
            errors.append(f"{path.name}: audio contains non-finite samples")
            return None
        peak = float(np.max(np.abs(samples), initial=0))
        ceiling = {"PCM_16": 1 - 2**-15, "PCM_24": 1 - 2**-23}.get(spec.subtype, 1)
        if np.any(samples >= ceiling) or np.any(samples <= -1):
            warnings.append(f"{path.name}: possible clipping at full scale")
        metrics.update(frames=header.frames, peak=peak)
        return samples

    cursor = 0
    samples = inspect(combined, expected_frames, stats["combined"])
    for segment in segments:
        if segment.start_frame != cursor or segment.frames < 0:
            errors.append(f"{segment.label}: invalid segment boundary")
        cursor = segment.start_frame + segment.frames
        if samples is None:
            continue
        start = segment.start_frame
        if segment.kind == "silence" and np.any(samples[start:cursor] != 0):
            errors.append(f"{segment.label} at frame {start}: silence contains nonzero samples")
        if 0 < start < len(samples) and np.max(np.abs(samples[start] - samples[start - 1])) > 0.1:
            warnings.append(f"{combined.name}: possible click at frame {start}")

    stem_lengths = {segment.frames for segment in segments if segment.kind == "stem"}
    stem_frames = min(stem_lengths) if stem_lengths else None
    for path in stems:
        metrics = stats["stems"][str(path)] = {}
        samples = inspect(path, None, metrics)
        if samples is None:
            continue
        if stem_frames is not None and abs(len(samples) - stem_frames) > 1:
            errors.append(f"{path.name}: unexpected stem length {len(samples)} frames")
        if not np.any(samples):
            warnings.append(f"{path.name}: silent stem")
        for previous_path, previous in seen_stems:
            if np.array_equal(samples, previous):
                warnings.append(f"{path.name}: duplicate stem of {previous_path.name}")
                break
        seen_stems.append((path, samples))
        if len(samples) and np.max(np.abs(samples[0] - samples[-1])) > 0.1:
            warnings.append(f"{path.name}: possible click at the loop boundary")
    return {"ok": not errors, "errors": errors, "warnings": warnings, "stats": stats}
