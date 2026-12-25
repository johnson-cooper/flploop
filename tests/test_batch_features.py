import numpy as np
import soundfile as sf

from flploop import audio
from flploop.classify import classify
from flploop.models import Arrangement, Channel, Clip, Note, ProjectInfo
from flploop.naming import loop_name, project_folder_name


def test_instrument_outside_the_playlist_is_never_selected():
    channels = [Channel(i, f"Lead {i}", "instrument", "Serum2", None, None, "Fruity Wrapper", i, True)
                for i in (1, 2, 3)]
    notes = {n: [Note(n, t * 96, 96, 60 + t, 100) for t in range(8)] for n in (1, 2, 3)}
    clips = [Clip(0, 768, 1, "pattern", 1, None, False, True),
             Clip(0, 768, 2, "pattern", 2, None, True, True)]  # muted; pattern 3 is never placed
    info = ProjectInfo("x.flp", "0", "26", 140.0, 96, 4, 4, channels, notes, {}, [Arrangement(0, "a", clips)], 0)
    assert [i.include for i in classify(info, [], {})] == [True, False, False]


def test_loop_names_are_stable_and_unique():
    first = loop_name("abc123def456")
    assert first == loop_name("abc123def456")
    taken = {first}
    for _ in range(200):  # far more than the single-word list
        name = loop_name("abc123def456", taken)
        assert name not in taken
        taken.add(name)
    assert project_folder_name("{name} - {bpm} BPM", name=first, bpm="150") == f"{first} - 150 BPM"


def test_mp3_copy_is_readable(tmp_path):
    tone = 0.3 * np.sin(np.linspace(0, 2000, 44100, dtype=np.float32))
    sf.write(tmp_path / "a.wav", np.column_stack([tone, tone]), 44100, subtype="PCM_24")
    audio.export_mp3(tmp_path / "a.wav", tmp_path / "MP3" / "a.mp3")
    info = sf.info(tmp_path / "MP3" / "a.mp3")
    assert (info.format, info.samplerate, info.channels) == ("MP3", 44100, 2)
    assert abs(info.duration - 1.0) < 0.1
    assert 30_000 < (tmp_path / "MP3" / "a.mp3").stat().st_size < 50_000  # ~320 kbps


def test_temporary_renders_go_beside_the_project_and_are_not_scanned(tmp_path):
    from types import SimpleNamespace

    from flploop import pipeline
    from flploop.models import Settings

    (tmp_path / "beat.flp").write_bytes(b"")
    analysis = SimpleNamespace(project=SimpleNamespace(path=str(tmp_path / "beat.flp")))
    base = pipeline._work_base(analysis, Settings(output_dir=str(tmp_path / "out")))
    assert base == tmp_path.resolve() / ".flploop_work"
    (base / "job").mkdir()
    (base / "job" / "stem.flp").write_bytes(b"")
    assert pipeline.find_projects([str(tmp_path)]) == [tmp_path / "beat.flp"]
