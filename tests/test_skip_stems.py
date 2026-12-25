import json
from pathlib import Path

import numpy as np
import soundfile as sf

from flploop import pipeline
from flploop.models import (Analysis, Arrangement, Channel, Clip, Instrument, KeyEstimate, Melodic, Note,
                            ProjectInfo, Section, Settings, Status)
from flploop.render import fl


def render_skip_stems(monkeypatch, tmp_path, **options):
    source = tmp_path / "beat.flp"
    source.write_bytes(b"x")
    info = ProjectInfo(str(source), pipeline.load_hash(source), "26", 120.0, 96, 4, 4,
                       [Channel(1, "Lead", "instrument", "Serum2", None, None, "Fruity Wrapper", 1, True)],
                       {1: [Note(1, 0, 96, 60, 100)]}, {},
                       [Arrangement(0, "a", [Clip(0, 3072, 1, "pattern", 1, None, False, True)])], 0)
    lead = Instrument(1, "Lead", "Serum 2", "lead", Melodic.CONFIRMED_MELODY, 0.9, [], True)
    analysis = Analysis(info, [lead], KeyEstimate("C", "minor", 0.9), [Section(0, 0, 8, 1.0)])
    jobs = []

    def fake_variant(source, dest, info, window, solo, dry, repeat_short=False):
        jobs.append(dest.stem)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"")
        return type("R", (), {"warnings": []})()

    def fake_render(exe, variants, out, *args, **kwargs):
        out.mkdir(parents=True)
        tone = np.full((int(17 * 2 * 44100), 2), 0.25, dtype=np.float32)
        sf.write(out / "full.wav", tone, 44100, subtype="FLOAT")
        return fl.RenderOutcome(outputs={"full": out / "full.wav"})

    monkeypatch.setattr(pipeline, "build_variant", fake_variant)
    monkeypatch.setattr(pipeline.fl, "render_folder", fake_render)
    monkeypatch.setattr(pipeline.fl, "pick_installation", lambda *a: Path("FL64.exe"))
    result = pipeline.process(analysis, Settings(output_dir=str(tmp_path / "out"), skip_stems=True,
                                                 name_tag="@me", min_free_gb=0, **options))
    assert result.status == Status.SUCCESS, result.messages
    assert jobs == ["full"]
    return result


def test_skip_stems_renders_only_the_full_melody(monkeypatch, tmp_path):
    result = render_skip_stems(monkeypatch, tmp_path)
    files = sorted(p.name for p in result.out_dir.rglob("*") if p.is_file())
    assert len(files) == 2 and "metadata.json" in files  # the loop and its notes, nothing else
    loop = next(result.out_dir.glob("*.wav"))
    assert loop.name.endswith("@me.wav") and sf.info(loop).frames == 16 * 44100  # exactly 8 bars at 120 BPM
    assert json.loads((result.out_dir / "metadata.json").read_text())["segments"][0]["frames"] == 16 * 44100
    assert not (result.out_dir / "Stems").exists()


def test_mp3_only_leaves_no_wav(monkeypatch, tmp_path):
    result = render_skip_stems(monkeypatch, tmp_path, mp3_only=True, export_mp3=True)
    files = sorted(p.relative_to(result.out_dir) for p in result.out_dir.rglob("*") if p.is_file())
    assert sorted(f.suffix for f in files) == [".json", ".mp3"]
    assert all(len(f.parts) == 1 for f in files)  # in the pack itself, not an MP3 subfolder


def test_keep_flp_name(monkeypatch, tmp_path):
    result = render_skip_stems(monkeypatch, tmp_path, keep_flp_name=True)
    assert result.out_dir.name == "beat @me"
    assert (result.out_dir / "beat @me.wav").is_file()
