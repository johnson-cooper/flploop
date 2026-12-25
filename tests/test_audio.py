import numpy as np
import pytest
import soundfile as sf

from flploop.audio import bar_frames, build_combined, extract_loop, load, validate
from flploop.models import AudioSpec, Segment


def test_cut_wrap_and_padding(tmp_path):
    render = tmp_path / "render.wav"
    cut = tmp_path / "cut.wav"
    wrap = tmp_path / "wrap.wav"
    spec = AudioSpec(44100, "FLOAT", "WAV")
    samples = np.array([0.125, -0.25, 0.375, -0.5, 0.625], dtype=np.float32)
    sf.write(render, samples, 44100, subtype="FLOAT")
    extract_loop(render, cut, 3, spec, "cut")
    extract_loop(render, wrap, 3, spec, "wrap")
    assert np.array_equal(load(cut)[0], np.repeat(samples[:3, None], 2, axis=1))
    assert np.array_equal(load(wrap)[0], [[-0.5, -0.5], [0.625, 0.625], [0, 0]])
    assert sf.info(wrap).subtype == "FLOAT"
    with pytest.raises(ValueError, match="48000 Hz"):
        extract_loop(render, cut, 3, AudioSpec(48000), "cut")
    with pytest.raises(ValueError, match="must differ"):
        extract_loop(render, render, 3, spec, "cut")


def test_combined_rounds_from_zero_and_preserves_digital_silence(tmp_path):
    spec = AudioSpec(44100, "PCM_24", "FLAC")
    tempo = 151.3
    source = tmp_path / "stem.flac"
    combined = tmp_path / "combined.flac"
    bars = 1
    frames = bar_frames(bars, tempo, 7, 8, spec.sample_rate)
    sf.write(source, np.full((frames, 2), 1 / 32, dtype=np.float32), spec.sample_rate, subtype=spec.subtype)
    parts = [(str(index), "full" if index == 0 else "stem", source) for index in range(12)]
    segments = build_combined(parts, combined, spec, tempo, 7, 8, bars, 2, True)
    assert [segment.start_frame for segment in segments] == [
        bar_frames(index // 2 * 3 + index % 2, tempo, 7, 8, spec.sample_rate)
        for index in range(len(segments))
    ]
    data, _ = load(combined)
    assert len(data) == bar_frames(36, tempo, 7, 8, spec.sample_rate)
    for segment in segments:
        part = data[segment.start_frame:segment.start_frame + segment.frames]
        if segment.kind == "silence":
            assert np.count_nonzero(part) == 0
        else:
            body = min(frames, segment.frames)
            fade_in, fade_out = spec.sample_rate // 1000, spec.sample_rate * 3 // 1000
            assert np.all(part[fade_in:min(body, segment.frames - fade_out)] == 1 / 32)
            assert np.all(part[0] == 0) and np.all(part[-1] == 0)  # no click into the silence
    assert validate(combined, [source], segments, spec)["ok"]
    data[segments[1].start_frame, 0] = 2**-23
    sf.write(combined, data, spec.sample_rate, subtype=spec.subtype)
    report = validate(combined, [source], segments, spec)
    assert not report["ok"]
    assert any("nonzero" in error for error in report["errors"])


def test_validator_reports_clipping_silent_duplicate_and_loop_seam(tmp_path):
    spec = AudioSpec(8000)
    full, clipped, duplicate, silence = (tmp_path / name for name in (
        "combined.wav", "clip.wav", "duplicate.wav", "silent.wav"
    ))
    data = np.zeros((10, 2), dtype=np.float32)
    data[0] = -1
    for path in (clipped, duplicate):
        sf.write(path, data, spec.sample_rate, subtype=spec.subtype)
    sf.write(silence, np.zeros_like(data), spec.sample_rate, subtype=spec.subtype)
    sf.write(full, data, spec.sample_rate, subtype=spec.subtype)
    report = validate(full, [clipped, duplicate, silence], [Segment("Stem", "stem", 0, 10)], spec)
    assert report["ok"]
    assert all(any(term in warning for warning in report["warnings"])
               for term in ("clipping", "silent stem", "duplicate stem", "click"))
