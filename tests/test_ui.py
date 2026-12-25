import sys
import time
from types import SimpleNamespace

import numpy as np
import soundfile as sf
from PySide6.QtCore import Qt, QThread
from PySide6.QtWidgets import QApplication

from flploop.db import Database
from flploop.models import (
    Analysis, Arrangement, Channel, Clip, Instrument, KeyEstimate, Melodic, PluginRecord,
    ProcessResult, ProjectInfo, Section, Settings, Status,
)
from flploop.ui.app import MainWindow
from flploop.ui.preview import preview_segments


def _wait(app, condition):
    deadline = time.monotonic() + 5
    while not condition():
        app.processEvents()
        if time.monotonic() >= deadline:
            raise AssertionError("Timed out waiting for desktop worker")
        time.sleep(0.005)
    app.processEvents()


def test_desktop_scan_inspection_and_queue_with_fake_pipeline(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    source = tmp_path / "beat.flp"
    source.write_bytes(b"placeholder project")
    db = Database(tmp_path / "catalog.sqlite")
    db.save_settings(Settings(source_dirs=[str(tmp_path)], output_dir=str(tmp_path), music_bars=4))
    routines, captured = [], []

    def find_projects(dirs):
        assert QThread.currentThread() != app.thread()
        assert dirs == [str(tmp_path)]
        routines.append("scan")
        return [source]

    def analyze(path, settings, plugins, overrides):
        assert QThread.currentThread() != app.thread()
        routines.append("analysis")
        assert path == source and plugins[0].kind == "instrument"
        project = ProjectInfo(str(path), "hash", "26", 150, 96, 4, 4,
                              [Channel(1, "Keys", "instrument", "Synth", None, None, None, 0, True)],
                              {}, {}, [Arrangement(0, "Beat", [Clip(0, 4224, 1, "channel", None, 1, False, True)])], 0)
        item = Instrument(1, "Keys", "Synth", "keys", Melodic.CONFIRMED_MELODY, 1.0, ["Melodic"],
                          include=True, installed=True)
        return Analysis(project, [item], KeyEstimate("B", "minor", 1.0), [Section(0, 0, 4, 1.0)])

    def process(analysis, settings, section, progress, cancelled):
        assert QThread.currentThread() != app.thread() and not cancelled()
        captured.append((analysis.instruments[0].include, section.start_tick))
        progress("Fake render complete", 1.0)
        return ProcessResult(Status.SUCCESS, tmp_path, ["Fake export completed"])

    monkeypatch.setitem(sys.modules, "flploop.pipeline",
                        SimpleNamespace(find_projects=find_projects, analyze=analyze, process=process))
    monkeypatch.setattr("flploop.ui.app.discover_plugins",
                        lambda dirs: [PluginRecord("Synth", None, "native", "instrument")])

    window = MainWindow(db)
    window.show()
    try:
        window.scan()
        _wait(app, lambda: window.worker is None)
        assert routines == ["scan"]
        assert window.project_table.rowCount() == 1
        window.project_table.selectRow(0)
        window.inspect()
        _wait(app, lambda: window.worker is None)
        assert window.project_summary.text() == "150 BPM  ·  4/4  ·  B Minor"
        assert window.timeline.segments
        override = window.instrument_table.cellWidget(0, 2)
        override.setCurrentIndex(override.findData("probable_melody"))
        _wait(app, lambda: window.worker is None)
        assert set(db.load_overrides().values()) == {"probable_melody"}
        window.instrument_table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
        assert not window.timeline.segments
        window.start_bar.setValue(3)
        window.queue_current()
        window.start_queue()
        _wait(app, lambda: window.worker is None and not window.running_queue)
        assert captured == [(False, 768)]
        assert db.list_queue()[0]["state"] == "success"

        audio = tmp_path / "preview.wav"
        sf.write(audio, np.full((8000, 2), 1 / 32, dtype=np.float32), 8000)
        window.open_audio(audio)
        _wait(app, lambda: window.worker is None)
        assert window.waveform.duration == 1000 and window.play_button.isEnabled()
        assert len(window.waveform.envelope) <= 900
    finally:
        if window.worker:
            _wait(app, lambda: window.worker is None)
        window.close()
        db.close()


def test_timeline_counts_silence_and_uses_combined_export_options():
    project = ProjectInfo("beat.flp", "hash", "26", 151.3, 96, 7, 8, [], {}, {},
                          [Arrangement(0, "Beat", [Clip(0, 1000, 1, "channel", None, 1, False, True)])], 0)
    stems = [Instrument(1, "Keys", "Synth", "keys", Melodic.PROBABLE_MELODY, 0.8, include=True)]
    settings = Settings(full_melody_first=True, export_full_melody=False, export_stems=False,
                        music_bars=3, silence_bars=2, trailing_silence=True)
    section = Section(0, 0, 3, 1)
    segments = preview_segments(project, stems, settings, section)
    assert [item.kind for item in segments] == ["full", "silence", "stem", "silence"]
    assert all(current.start_frame + current.frames == following.start_frame
               for current, following in zip(segments, segments[1:]))
    settings.full_melody_first = False
    assert [item.kind for item in preview_segments(project, stems, settings, section)] == ["stem", "silence"]
