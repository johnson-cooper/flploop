"""FLPloop desktop entry point."""
from __future__ import annotations

import ctypes
import hashlib
import os
import sys
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from threading import Event

from PySide6.QtCore import Qt, QThread, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QCloseEvent, QDesktopServices, QIcon
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar,
    QPushButton, QSpinBox, QSplitter, QStackedWidget, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from ..classify import override_key
from ..db import Database, melody_fingerprint
from ..keydetect import detect_key
from ..models import Analysis, Melodic, Section, Status
from ..plugins import discover_plugins
from ..render.fl import app_data
from ..section import rank_sections
from .preview import Timeline, Waveform, preview_segments, read_waveform
from .settings import SettingsPage

_PRIMARY = """QWidget { color:#e9edf5; font-family:'Segoe UI'; font-size:13px; }
QMainWindow, QWidget#surface { background:#10151f; }
QFrame[card="true"], QGroupBox { background:#191f2b; border:1px solid #303849; border-radius:9px; }
QGroupBox { margin-top:12px; padding:15px 12px 10px; font-weight:600; }
QGroupBox::title { subcontrol-origin:margin; left:14px; padding:0 7px; }
QLabel[muted="true"] { color:#a3adbf; }
QLabel[title="true"] { font-size:27px; font-weight:650; }
QLabel[metric="true"] { font-size:25px; font-weight:650; color:#62e5ba; }
QPushButton, QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox, QPlainTextEdit {
    background:#202838; border:1px solid #384254; border-radius:6px; padding:6px 9px;
}
QPushButton:hover { background:#2a374c; border-color:#8798af; }
QPushButton:disabled { color:#768197; border-color:#303849; }
QPushButton[primary="true"], QPushButton[nav="true"]:checked {
    background:#62e5ba; color:#0f2926; border-color:#62e5ba; font-weight:650;
}
QPushButton[primary="true"]:disabled { background:#35554f; color:#a3adbf; border-color:#35554f; }
QPushButton[nav="true"] { text-align:left; padding:10px 12px; }
QTableWidget { background:#191f2b; alternate-background-color:#1c2432; border:1px solid #303849;
    border-radius:7px; selection-background-color:#314766; }
QHeaderView::section { background:#232c3d; color:#aeb9cb; border:0; padding:8px; }
QProgressBar { border:1px solid #384254; border-radius:6px; background:#141b26; text-align:center; }
QProgressBar::chunk { background:#367a6b; border-radius:5px; }
QSplitter::handle { background:#303849; }
QToolTip { background:#242c3d; color:#edf0f4; border:1px solid #495369; }
"""
_USER = Qt.ItemDataRole.UserRole
_STATUS_NAMES = {status.value: status.value.replace("_", " ").title() for status in Status}
_QUEUE_NAMES = {"queued": "Queued", "running": "Running", "cancelled": "Cancelled", **_STATUS_NAMES}
_CLASS_NAMES = {
    Melodic.CONFIRMED_MELODY: "Confirmed melody",
    Melodic.PROBABLE_MELODY: "Probable melody",
    Melodic.UNCERTAIN: "Uncertain",
    Melodic.PROBABLE_PERCUSSION: "Probable percussion",
    Melodic.CONFIRMED_PERCUSSION: "Confirmed percussion",
}


def _label(text, *, muted=False, title=False):
    widget = QLabel(text)
    widget.setProperty("muted", muted)
    widget.setProperty("title", title)
    return widget


def _table(headings, widths, stretch=0):
    widget = QTableWidget(0, len(headings))
    widget.setHorizontalHeaderLabels(headings)
    widget.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    widget.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
    widget.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    widget.setAlternatingRowColors(True)
    widget.verticalHeader().hide()
    widget.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    for column, width in enumerate(widths):
        widget.setColumnWidth(column, width)
    widget.horizontalHeader().setSectionResizeMode(stretch, QHeaderView.ResizeMode.Stretch)
    widget.horizontalHeader().setMinimumSectionSize(90)
    return widget


def _button(text, callback, *, primary=False):
    button = QPushButton(text)
    button.setProperty("primary", primary)
    button.clicked.connect(callback)
    return button


def _elapsed(milliseconds):
    seconds = max(0, milliseconds) // 1000
    return f"{seconds // 60}:{seconds % 60:02d}"


def stale_projects(paths, source_dirs):
    """Entries a refresh should drop: files that are gone, or outside every source folder.

    A folder or drive that cannot be reached right now proves nothing, so its entries are kept.
    """
    roots = [(os.path.normcase(str(Path(folder).resolve())).rstrip("\\/") + os.sep, os.path.isdir(folder))
             for folder in source_dirs]
    stale = []
    for path in paths:
        key = os.path.normcase(path)
        inside = [reachable for root, reachable in roots if key.startswith(root)]
        if inside:
            if all(inside) and not os.path.isfile(path):
                stale.append(path)
        elif roots or (os.path.isdir(Path(path).anchor) and not os.path.isfile(path)):
            stale.append(path)
    return stale


def _scan(db, settings):
    from ..pipeline import find_projects

    paths = find_projects(settings.source_dirs)
    errors = []
    for path in paths:
        try:
            with Path(path).open("rb") as handle:
                digest = hashlib.file_digest(handle, "sha256").hexdigest()
        except OSError as exc:
            errors.append(f"{path}: {exc}")
            continue
        db.upsert_project(path, digest)
    plugins = discover_plugins(settings.vst_dirs)
    db.save_plugins(plugins)
    return errors


def _analyze(db, path, settings):
    from ..pipeline import analyze

    plugins = db.load_plugins()
    if not plugins:
        plugins = discover_plugins(settings.vst_dirs)
        db.save_plugins(plugins)
    analysis = analyze(Path(path), settings, plugins, db.load_overrides())
    fingerprint = melody_fingerprint(
        analysis.project, {item.channel_iid for item in analysis.instruments if item.include}
    )
    db.save_analysis(analysis, fingerprint)
    return analysis


class _Worker(QThread):
    progress = Signal(str, float)

    def __init__(self, work, parent):
        super().__init__(parent)
        self.work = work
        self.cancelled = Event()
        self.result = None
        self.error = None

    def run(self):
        try:
            self.result = self.work(self.progress.emit, self.cancelled.is_set)
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"


class MainWindow(QMainWindow):
    def __init__(self, db: Database):
        super().__init__()
        self.db = db
        self.settings = db.load_settings()
        self.analysis: Analysis | None = None
        self.worker: _Worker | None = None
        self.on_complete = None
        self.active_job: dict | None = None
        self.running_queue = False
        self.closing = False
        self.skip_table_changes = False
        self.preview_path: Path | None = None
        self.db.recover_interrupted()

        self.setWindowTitle("FLPloop")
        self.resize(1340, 840)
        self.setMinimumSize(1020, 680)
        self.setStyleSheet(_PRIMARY)

        root = QWidget(objectName="surface")
        self.setCentralWidget(root)
        shell = QHBoxLayout(root)
        shell.setContentsMargins(16, 16, 18, 16)
        shell.setSpacing(18)

        rail = QFrame()
        rail.setProperty("card", True)
        rail.setFixedWidth(178)
        nav = QVBoxLayout(rail)
        nav.setContentsMargins(11, 15, 11, 14)
        nav.addWidget(_label("FLPloop"))
        nav.addSpacing(14)
        shell.addWidget(rail)

        self.pages = QStackedWidget()
        shell.addWidget(self.pages, 1)
        self.settings_page = SettingsPage(self.settings)
        self.settings_page.saved.connect(self._save_settings)
        self.nav = []
        for name, page in (
            ("Dashboard", self._dashboard_page()), ("Projects", self._projects_page()),
            ("Queue", self._queue_page()), ("Settings", self._heading_page("Settings", self.settings_page)),
        ):
            index = self.pages.addWidget(page)
            nav_button = _button(name, lambda checked=False, i=index: self._navigate(i))
            nav_button.setProperty("nav", True)
            nav_button.setCheckable(True)
            self.nav.append(nav_button)
            nav.addWidget(nav_button)
        nav.addStretch()
        self._navigate(0)
        self._refresh()

    def _heading_page(self, title, contents):
        frame = QWidget()
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(_label(title, title=True))
        layout.addSpacing(6)
        layout.addWidget(contents, 1)
        return frame

    def _navigate(self, index):
        self.pages.setCurrentIndex(index)
        for current, button in enumerate(self.nav):
            button.setChecked(current == index)

    def _dashboard_page(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        grid = QGridLayout()
        self.metrics = {}
        for index, title in enumerate(("Projects", "Analyzed", "Successful", "Pending",
                                       "Needs review", "Failed", "Instrument plugins", "Missing plugins")):
            card = QFrame()
            card.setProperty("card", True)
            box = QVBoxLayout(card)
            box.setContentsMargins(16, 12, 16, 12)
            box.addWidget(_label(title, muted=True))
            metric = _label("0")
            metric.setProperty("metric", True)
            box.addWidget(metric)
            self.metrics[title] = metric
            grid.addWidget(card, index // 4, index % 4)
        layout.addLayout(grid)
        self.locations = _label("", muted=True)
        self.locations.setWordWrap(True)
        layout.addWidget(self.locations)
        naming = QHBoxLayout()
        naming.addWidget(_label("Name added to every loop and stem"))
        self.name_tag = QLineEdit(self.settings.name_tag)
        self.name_tag.setPlaceholderText("e.g. @yourname (leave empty for none)")
        self.name_tag.setAccessibleName("Name added to every file")
        self.name_tag.setMaxLength(40)
        self.name_tag.textChanged.connect(self._set_name_tag)
        naming.addWidget(self.name_tag, 1)
        layout.addLayout(naming)
        self.full_auto = QCheckBox("Full automation: decide everything for me, never hold packs for review")
        self.full_auto.setChecked(self.settings.full_auto)
        self.full_auto.toggled.connect(self._set_full_auto)
        layout.addWidget(self.full_auto)
        self.skip_stems = QCheckBox("Skip stems: render only the full melody loop (much faster)")
        self.skip_stems.setChecked(self.settings.skip_stems)
        self.skip_stems.toggled.connect(self._set_skip_stems)
        layout.addWidget(self.skip_stems)
        self.mp3_only = QCheckBox("MP3 only: save no WAV files (320 kbps, smaller, not sample-accurate)")
        self.mp3_only.setChecked(self.settings.mp3_only)
        self.mp3_only.toggled.connect(self._set_mp3_only)
        layout.addWidget(self.mp3_only)
        self.keep_flp_name = QCheckBox("Keep FLP names: name loops and stems after the project file")
        self.keep_flp_name.setChecked(self.settings.keep_flp_name)
        self.keep_flp_name.toggled.connect(self._set_keep_flp_name)
        layout.addWidget(self.keep_flp_name)
        actions = QHBoxLayout()
        actions.addWidget(_button("Render a whole folder…", self.render_folder, primary=True))
        actions.addWidget(_button("Scan source folders", self.scan))
        actions.addWidget(_button("Browse projects", lambda: self._navigate(1)))
        actions.addStretch()
        layout.addLayout(actions)
        layout.addStretch()
        return self._heading_page("Dashboard", widget)

    def _projects_page(self):
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        browser = QWidget()
        left = QVBoxLayout(browser)
        left.setContentsMargins(0, 0, 5, 0)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search projects")
        self.search.setAccessibleName("Search projects")
        self.search.textChanged.connect(self._refresh_projects)
        self.project_filter = QComboBox()
        self.project_filter.setAccessibleName("Filter projects by status")
        self.project_filter.addItem("All statuses", "")
        for value, label in _STATUS_NAMES.items():
            self.project_filter.addItem(label, value)
        self.project_filter.currentIndexChanged.connect(self._refresh_projects)
        left.addWidget(self.search)
        left.addWidget(self.project_filter)
        self.project_table = _table(["Project", "Status"], [220, 130])
        self.project_table.cellDoubleClicked.connect(self.inspect)
        left.addWidget(self.project_table)
        left.addWidget(_button("Analyze selected project", self.inspect, primary=True))
        left.addWidget(_button("Queue projects in this view", self.queue_visible))
        tidy = QHBoxLayout()
        refresh = _button("Refresh list", self.refresh_list)
        refresh.setToolTip("Drop moved or deleted projects and ones outside your source folders, then rescan")
        clear = _button("Clear list", self.clear_list)
        clear.setToolTip("Remove every project from this list. Your FLPs and exports are not touched")
        tidy.addWidget(refresh)
        tidy.addWidget(clear)
        left.addLayout(tidy)
        splitter.addWidget(browser)

        inspector = QWidget()
        pane = QVBoxLayout(inspector)
        pane.setContentsMargins(6, 0, 0, 0)
        self.project_name = _label("Project inspector")
        self.project_name.setStyleSheet("font-size:19px; font-weight:650")
        pane.addWidget(self.project_name)
        self.project_summary = _label("Select a project to analyze its arrangement.", muted=True)
        self.project_summary.setWordWrap(True)
        pane.addWidget(self.project_summary)

        self.instrument_table = _table(["Include", "Instrument", "Classification override"], [90, 260, 240], stretch=1)
        self.instrument_table.itemChanged.connect(self._update_includes)
        pane.addWidget(self.instrument_table, 2)
        self.instrument_reason = _label("", muted=True)
        self.instrument_reason.setWordWrap(True)
        self.instrument_table.itemSelectionChanged.connect(self._show_instrument_reason)
        pane.addWidget(self.instrument_reason)

        section = QHBoxLayout()
        section.addWidget(_label("Section start bar"))
        self.start_bar = QSpinBox()
        self.start_bar.setAccessibleName("Section start bar")
        self.start_bar.setRange(0, 1)
        self.start_bar.setSpecialValueText("Automatic")
        self.start_bar.valueChanged.connect(self._refresh_timeline)
        section.addWidget(self.start_bar)
        section.addStretch()
        section.addWidget(_button("Queue this project", self.queue_current, primary=True))
        pane.addLayout(section)
        self.timeline = Timeline()
        pane.addWidget(self.timeline)
        self.total = _label("Full melody · Stems · Silence", muted=True)
        pane.addWidget(self.total)

        self.waveform = Waveform()
        self.player = QMediaPlayer(self)
        self.audio_output = QAudioOutput(self)
        self.player.setAudioOutput(self.audio_output)
        self.player.positionChanged.connect(self.waveform.set_position)
        self.player.positionChanged.connect(self._playback_position)
        self.player.errorOccurred.connect(lambda error, message: self.statusBar().showMessage(message))
        self.waveform.seek.connect(self.player.setPosition)
        pane.addWidget(self.waveform)
        audio = QHBoxLayout()
        self.preview_info = _label("", muted=True)
        audio.addWidget(_button("Open audio…", self.choose_audio))
        self.play_button = _button("Play", self.toggle_audio)
        self.play_button.setEnabled(False)
        audio.addWidget(self.play_button)
        audio.addWidget(self.preview_info, 1)
        self.player.playbackStateChanged.connect(self._playback_state)
        pane.addLayout(audio)

        splitter.addWidget(inspector)
        splitter.setSizes([340, 780])
        return self._heading_page("Projects", splitter)

    def _queue_page(self):
        body = QWidget()
        layout = QVBoxLayout(body)
        actions = QHBoxLayout()
        for text, handler, primary in (
            ("Start / Resume", self.start_queue, True), ("Pause after project", self.pause_queue, False),
            ("Cancel", self.cancel_job, False), ("Retry", self.retry_job, False),
            ("Open folder", self.open_output, False),
            ("Clear queue", self.clear_queue, False),
        ):
            actions.addWidget(_button(text, handler, primary=primary))
        actions.addStretch()
        layout.addLayout(actions)
        self.queue_table = _table(["Project", "State", "Last message"], [320, 120, 420])
        self.queue_table.itemSelectionChanged.connect(self._show_job_message)
        layout.addWidget(self.queue_table, 3)
        self.progress = QProgressBar()
        self.progress.setFormat("Ready")
        layout.addWidget(self.progress)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setAccessibleName("Queue log")
        self.log.setMaximumBlockCount(4000)
        layout.addWidget(self.log, 2)
        return self._heading_page("Batch queue", body)

    def _set_full_auto(self, on):
        self.settings.full_auto = on
        self.db.save_settings(self.settings)
        self.settings_page._controls["full_auto"].setChecked(on)

    def _set_skip_stems(self, on):
        self.settings.skip_stems = on
        self.db.save_settings(self.settings)
        self.settings_page._controls["skip_stems"].setChecked(on)
        self._refresh_timeline()

    def _set_mp3_only(self, on):
        self.settings.mp3_only = on
        self.db.save_settings(self.settings)
        self.settings_page._controls["mp3_only"].setChecked(on)

    def _set_keep_flp_name(self, on):
        self.settings.keep_flp_name = on
        self.db.save_settings(self.settings)
        self.settings_page._controls["keep_flp_name"].setChecked(on)

    def _set_name_tag(self, text):
        self.settings.name_tag = text.strip()
        self.db.save_settings(self.settings)
        self.settings_page._controls["name_tag"].setText(text)

    def _save_settings(self, settings):
        self.keep_flp_name.blockSignals(True)
        self.keep_flp_name.setChecked(settings.keep_flp_name)
        self.keep_flp_name.blockSignals(False)
        self.mp3_only.blockSignals(True)
        self.mp3_only.setChecked(settings.mp3_only)
        self.mp3_only.blockSignals(False)
        self.skip_stems.blockSignals(True)
        self.skip_stems.setChecked(settings.skip_stems)
        self.skip_stems.blockSignals(False)
        self.full_auto.blockSignals(True)
        self.full_auto.setChecked(settings.full_auto)
        self.full_auto.blockSignals(False)
        self.name_tag.blockSignals(True)
        self.name_tag.setText(settings.name_tag)
        self.name_tag.blockSignals(False)
        if settings.vst_dirs != self.settings.vst_dirs:
            self.db.save_plugins([])
        self.db.save_settings(settings)
        self.settings = settings
        self._refresh()
        self._refresh_timeline()
        self.statusBar().showMessage("Settings saved", 5000)

    def _refresh(self):
        projects = self.db.list_projects()
        jobs = self.db.list_queue()
        summaries = [row["summary"] for row in projects if row["summary"]]
        status = [row["status"] for row in projects]
        missing = {item["plugin"] for summary in summaries for item in summary["instruments"]
                   if item["installed"] is False}
        counts = (len(projects), len(summaries), status.count("success"),
                  status.count("pending") + status.count("analyzed"), status.count("needs_review"),
                  status.count("failed"),
                  sum(record.kind == "instrument" for record in self.db.load_plugins()), len(missing))
        for metric, count in zip(self.metrics.values(), counts):
            metric.setText(str(count))
        source = ", ".join(self.settings.source_dirs) or "No source folders configured"
        output = self.settings.output_dir or "No output folder configured"
        self.locations.setText(f"Sources  ·  {source}\nOutput  ·  {output}\n"
                               f"Estimated export size for analyzed projects  ·  {self._storage(summaries)}")
        self._refresh_projects()
        self._refresh_queue(jobs)

    def _storage(self, summaries):
        """Combined file plus stems plus full melody, from each analyzed project's tempo and instruments."""
        s = self.settings
        sample = {"PCM_16": 2, "PCM_24": 3, "FLOAT": 4}[s.subtype] * 2 * s.sample_rate
        total = 0.0
        for summary in summaries:
            stems = sum(item["include"] for item in summary["instruments"])
            if not stems:
                continue
            bar = 240.0 / summary["tempo"] * summary["numerator"] / summary["denominator"]
            combined = (stems + 1) * s.music_bars + stems * s.silence_bars
            total += bar * (combined + (stems + 1) * s.music_bars) * sample
        return f"{total / 1e9:.2f} GB" if total >= 1e8 else f"{total / 1e6:.0f} MB"

    def _refresh_projects(self):
        if not hasattr(self, "project_table"):
            return
        selected = self._selected(self.project_table)
        query = self.search.text().casefold().strip()
        state = self.project_filter.currentData()
        rows = [row for row in self.db.list_projects() if query in row["path"].casefold()
                and (not state or state == row["status"])]
        self.project_table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            item = QTableWidgetItem(Path(row["path"]).stem)
            item.setData(_USER, row["path"])
            item.setToolTip(row["path"])
            self.project_table.setItem(index, 0, item)
            self.project_table.setItem(index, 1, QTableWidgetItem(_STATUS_NAMES.get(row["status"], row["status"])))
            if row["path"] == selected:
                self.project_table.selectRow(index)

    def _refresh_queue(self, jobs):
        selected = self._selected(self.queue_table)
        self.queue_table.blockSignals(True)
        try:
            self.queue_table.setRowCount(len(jobs))
            for index, job in enumerate(jobs):
                item = QTableWidgetItem(Path(job["path"]).stem)
                item.setData(_USER, job)
                self.queue_table.setItem(index, 0, item)
                self.queue_table.setItem(index, 1, QTableWidgetItem(_QUEUE_NAMES.get(job["state"], job["state"])))
                message = QTableWidgetItem(job["message"].splitlines()[0] if job["message"] else "")
                message.setToolTip(job["message"])
                self.queue_table.setItem(index, 2, message)
                if selected and job["id"] == selected["id"]:
                    self.queue_table.selectRow(index)
        finally:
            self.queue_table.blockSignals(False)

    @staticmethod
    def _selected(table):
        row = table.currentRow()
        item = table.item(row, 0) if row >= 0 else None
        return item.data(_USER) if item is not None else None

    def _start(self, work, completed):
        if self.worker is not None:
            self.statusBar().showMessage("Another job is active", 4000)
            return False
        worker = _Worker(work, self)
        self.worker = worker
        self.on_complete = completed
        self.instrument_table.setEnabled(False)
        worker.progress.connect(self._progress)
        worker.finished.connect(self._finished)
        worker.start()
        return True

    @Slot()
    def _finished(self):
        worker = self.worker
        completed = self.on_complete
        self.worker = self.on_complete = None
        self.instrument_table.setEnabled(True)
        worker.deleteLater()
        completed(worker.result, worker.error)
        if self.closing:
            self.close()
        elif self.running_queue:
            QTimer.singleShot(0, self._claim_job)

    @Slot(str, float)
    def _progress(self, message, fraction):
        self.progress.setValue(round(max(0, min(1, fraction)) * 100))
        self.progress.setFormat(f"{message}   %p%")
        self.statusBar().showMessage(message)
        if self.active_job:
            self.log.appendPlainText(message)

    def scan(self):
        if not self.settings.source_dirs:
            self._navigate(3)
            self.statusBar().showMessage("Add at least one source folder", 5000)
            return
        settings = deepcopy(self.settings)

        def completed(result, error):
            self._refresh()
            self.statusBar().showMessage(error or f"Scan complete · {len(result)} unreadable files", 7000)
            for message in result or []:
                self.log.appendPlainText(message)

        if self._start(lambda *_: _scan(self.db, settings), completed):
            self.statusBar().showMessage("Scanning project and plugin folders…")

    def render_folder(self):
        """Pick a folder of beats, queue every project in it that is not done yet, and start."""
        if not self.settings.output_dir:
            self._navigate(3)
            self.statusBar().showMessage("Choose an output folder in Settings first", 5000)
            return
        folder = QFileDialog.getExistingDirectory(self, "Folder of FL Studio projects")
        if folder:
            self.queue_folder(folder)

    def queue_folder(self, folder, start=True):
        settings = deepcopy(self.settings)
        settings.source_dirs = [folder]

        def completed(result, error):
            if error:
                self.statusBar().showMessage(error, 9000)
                return
            from ..pipeline import find_projects

            records = [self.db.get_project(path) for path in find_projects([folder])]
            todo = [row for row in records if row and row["status"] not in ("success", "needs_review")]
            waiting = {job["path"] for job in self.db.list_queue() if job["state"] in ("queued", "running")}
            self.db.enqueue_many(row["path"] for row in todo if row["path"] not in waiting)
            for message in result or []:
                self.log.appendPlainText(message)
            self.log.appendPlainText(f"{len(todo)} to render, {len(records) - len(todo)} already done")
            self._refresh()
            self._navigate(2)
            if start and todo:
                self.start_queue()

        if self._start(lambda *_: _scan(self.db, settings), completed):
            self.statusBar().showMessage("Reading the folder…")

    def _confirm(self, question):
        return QMessageBox.question(self, "FLPloop", question) == QMessageBox.StandardButton.Yes

    def _forget(self, paths):
        removed = self.db.remove_projects(paths)
        self.analysis = None
        self.instrument_table.setRowCount(0)
        self.instrument_reason.clear()
        self.project_name.setText("Project inspector")
        self.project_summary.setText("Select a project to analyze its arrangement.")
        self.timeline.set_segments([], self.settings.sample_rate)
        self._refresh()
        return removed

    def refresh_list(self):
        if self.worker:
            self.statusBar().showMessage("Wait for the current job to finish", 5000)
            return
        stale = stale_projects([row["path"] for row in self.db.list_projects()], self.settings.source_dirs)
        if stale and self._confirm(f"Remove {len(stale)} projects that have moved, been deleted or are outside "
                                   "your source folders?\n\nNo files are touched."):
            self.log.appendPlainText(f"Removed {self._forget(stale)} projects from the list")
        if self.settings.source_dirs:
            self.scan()

    def clear_list(self):
        if self.worker:
            self.statusBar().showMessage("Wait for the current job to finish", 5000)
            return
        paths = [row["path"] for row in self.db.list_projects()]
        if paths and self._confirm(f"Remove all {len(paths)} projects from the list and the queue?\n\nYour FLPs "
                                   "and exports are not touched, but the app will forget which beats are done."):
            self.statusBar().showMessage(f"Removed {self._forget(paths)} projects", 7000)

    def inspect(self, *_):
        path = self._selected(self.project_table)
        if path:
            self._inspect(path)

    def _inspect(self, path, retained=None):
        settings = deepcopy(self.settings)

        def completed(analysis, error):
            if error:
                self.statusBar().showMessage(error, 9000)
                self.log.appendPlainText(error)
                return
            if retained:
                for item in analysis.instruments:
                    if item.channel_iid in retained:
                        item.include = retained[item.channel_iid]
            self._display_analysis(analysis)
            self._refresh()
            self.statusBar().showMessage("Analysis complete", 4000)

        if self._start(lambda *_: _analyze(self.db, path, settings), completed):
            self.statusBar().showMessage(f"Analyzing {Path(path).stem}…")

    def _display_analysis(self, analysis):
        if self.analysis is None or Path(self.analysis.project.path) != Path(analysis.project.path):
            self.start_bar.blockSignals(True)
            self.start_bar.setValue(0)
            self.start_bar.blockSignals(False)
        self.analysis = analysis
        project = analysis.project
        record = self.db.get_project(project.path)
        matches = self.db.duplicates(project.sha256, record["fingerprint"] if record else None, project.path)
        duplicate = f" · {len(matches)} possible duplicate(s)" if matches else ""
        self.project_name.setText(Path(project.path).stem)
        self.project_summary.setText(f"{project.tempo:g} BPM  ·  {project.numerator}/{project.denominator}  ·  "
                                     f"{analysis.key.label}{duplicate}")
        self.project_summary.setToolTip("\n".join([*project.warnings, *(row["path"] for row in matches)]))
        self.instrument_reason.clear()
        self.skip_table_changes = True
        self.instrument_table.setRowCount(len(analysis.instruments))
        overrides = self.db.load_overrides()
        channels = {channel.iid: channel for channel in project.channels}
        for row, instrument in enumerate(analysis.instruments):
            include = QTableWidgetItem()
            include.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            include.setCheckState(Qt.CheckState.Checked if instrument.include else Qt.CheckState.Unchecked)
            self.instrument_table.setItem(row, 0, include)
            channel = channels[instrument.channel_iid]
            label = QTableWidgetItem(f"{instrument.label}   ·   {channel.name} → {channel.insert_name or 'Master'}")
            label.setToolTip("\n".join(instrument.reasons))
            self.instrument_table.setItem(row, 1, label)
            key = override_key(channels[instrument.channel_iid])
            combo = QComboBox()
            combo.setAccessibleName(f"Classification override for {instrument.label}")
            automatic = "Automatic" if key in overrides else f"Automatic · {_CLASS_NAMES[instrument.status]}"
            combo.addItem(automatic, None)
            for value, label in _CLASS_NAMES.items():
                combo.addItem(label, value.value)
            index = combo.findData(overrides.get(key))
            combo.setCurrentIndex(max(0, index))
            combo.currentIndexChanged.connect(
                lambda _, control=combo, identity=key: self._override(identity, control)
            )
            self.instrument_table.setCellWidget(row, 2, combo)
        self.skip_table_changes = False
        end_tick = max((clip.position + clip.length for arrangement in project.arrangements
                        if arrangement.iid == project.main_arrangement for clip in arrangement.clips), default=0)
        bar = max(1, project.ticks_per_bar)
        self.start_bar.setRange(0, max(1, (end_tick + bar - 1) // bar))
        self.start_bar.setToolTip("Use bar 1 for the start of the arrangement")
        self._refresh_timeline()
        if record and record["out_dir"] and self.preview_path is None:
            self.statusBar().showMessage(f"Exports available in {record['out_dir']}", 5000)

    def _override(self, identity, control):
        if self.analysis is None:
            return
        self.db.set_override(identity, control.currentData())
        channels = {channel.iid: channel for channel in self.analysis.project.channels}
        retained = {item.channel_iid: item.include for item in self.analysis.instruments
                    if override_key(channels[item.channel_iid]) != identity}
        self._inspect(self.analysis.project.path, retained)

    def _update_includes(self, item):
        if self.skip_table_changes or not self.analysis or item.column() != 0:
            return
        self.analysis.instruments[item.row()].include = item.checkState() == Qt.CheckState.Checked
        self._refresh_timeline()

    def _show_instrument_reason(self):
        row = self.instrument_table.currentRow()
        if self.analysis and 0 <= row < len(self.analysis.instruments):
            instrument = self.analysis.instruments[row]
            availability = {True: "Plugin found", False: "Plugin missing", None: "Plugin availability unknown"}
            self.instrument_reason.setText(
                f"{availability[instrument.installed]} · {instrument.confidence:.0%} confidence · "
                + " · ".join(instrument.reasons)
            )
        else:
            self.instrument_reason.clear()

    def _refresh_timeline(self):
        if not self.analysis:
            return
        project = self.analysis.project
        section = self.analysis.sections[0] if self.analysis.sections else None
        bar = max(1, project.ticks_per_bar)
        manual_bar = self.start_bar.value()
        if manual_bar:
            section = Section(project.main_arrangement, (manual_bar - 1) * bar, self.settings.music_bars, 0)
        elif section:
            section = replace(section, bars=self.settings.music_bars)
        segments = preview_segments(project, self.analysis.instruments, self.settings, section)
        if not manual_bar and not segments:
            selected = {item.channel_iid for item in self.analysis.instruments if item.include}
            candidates = rank_sections(project, selected, self.settings.music_bars, limit=1)
            section = candidates[0] if candidates else None
            segments = preview_segments(project, self.analysis.instruments, self.settings, section)
        self.timeline.set_segments(segments, self.settings.sample_rate)
        duration = sum(segment.frames for segment in segments) / self.settings.sample_rate
        self.total.setText(f"Full melody · Stems · Silence   |   {duration:.2f} s total")
        if section and not manual_bar:
            self.start_bar.setSpecialValueText(f"Automatic · Bar {section.start_tick // bar + 1}")
        elif not section:
            self.start_bar.setSpecialValueText("Automatic")

    def queue_current(self):
        if not self.analysis:
            self.statusBar().showMessage("Analyze a project before queueing it", 4000)
            return
        payload = {"start_bar": self.start_bar.value(), "sha256": self.analysis.project.sha256,
                   "include": {str(item.channel_iid): item.include for item in self.analysis.instruments}}
        self.db.enqueue(self.analysis.project.path, payload)
        self._refresh()
        self._navigate(2)

    def queue_visible(self):
        self.db.enqueue_many(self.project_table.item(index, 0).data(_USER)
                             for index in range(self.project_table.rowCount()))
        self._refresh()
        self._navigate(2)

    def start_queue(self):
        if not self.settings.output_dir:
            self.statusBar().showMessage("Choose an output folder in Settings", 5000)
            self._navigate(3)
            return
        self.running_queue = True
        self._claim_job()

    def pause_queue(self):
        self.running_queue = False
        self.progress.setFormat("Pausing after this project" if self.active_job else "Paused")

    def cancel_job(self):
        if self.active_job and self.worker:
            self.running_queue = False
            self.worker.cancelled.set()
            self.progress.setFormat("Cancelling…")
            return
        job = self._selected(self.queue_table)
        if job and job["state"] == "queued":
            self.db.mark(job["id"], "cancelled", "Cancelled before processing")
            self._refresh()

    def clear_queue(self):
        removed = self.db.clear_queue()
        self._refresh()
        note = f"Removed {removed} queue entries"
        if self.active_job:
            note += "; the project being rendered will finish (Cancel stops it)"
        self.log.appendPlainText(note)
        self.statusBar().showMessage(note, 7000)

    def retry_job(self):
        job = self._selected(self.queue_table)
        if job and job["state"] in {"cancelled", "failed", "needs_review"}:
            self.db.enqueue(job["path"], job["payload"])
            self._refresh()

    def _show_job_message(self):
        job = self._selected(self.queue_table)
        if job and job["message"]:
            self.log.appendPlainText(f"{Path(job['path']).stem}\n{job['message']}")

    def _claim_job(self):
        if not self.running_queue or self.worker:
            return
        job = self.db.next()
        if not job:
            self.running_queue = False
            self.progress.setFormat("Queue complete")
            return
        self.active_job = job
        self._refresh()
        self.log.appendPlainText(f"Starting {Path(job['path']).stem}")
        settings = deepcopy(self.settings)

        def work(progress, cancelled):
            from ..pipeline import process

            progress("Reading the project", 0.0)
            analysis = _analyze(self.db, job["path"], settings)
            payload = job["payload"]
            includes = payload.get("include", {})
            if payload.get("sha256") == analysis.project.sha256:
                original = {item.channel_iid for item in analysis.instruments if item.include}
                for item in analysis.instruments:
                    item.include = includes.get(str(item.channel_iid), item.include)
                selected = {item.channel_iid for item in analysis.instruments if item.include}
                if selected != original:
                    analysis.key = detect_key(analysis.project, selected)
                    if not preview_segments(analysis.project, analysis.instruments, settings,
                                            analysis.sections[0] if analysis.sections else None):
                        analysis.sections = rank_sections(analysis.project, selected, settings.music_bars)
            section = None
            if start_bar := payload.get("start_bar"):
                section = Section(analysis.project.main_arrangement,
                                  (start_bar - 1) * analysis.project.ticks_per_bar,
                                  settings.music_bars, 0.0, ["Manual section start bar"])
            if cancelled():
                return None, True
            self.db.set_project_status(job["path"], Status.PROCESSING)
            result = process(analysis, settings, section=section, progress=progress, cancelled=cancelled)
            return result, cancelled()

        self._start(work, self._job_finished)

    def _job_finished(self, payload, error):
        job = self.active_job
        self.active_job = None
        result, cancelled = payload if payload else (None, False)
        if cancelled and (result is None or result.status != Status.SUCCESS):
            state, status, messages, out_dir = "cancelled", Status.ANALYZED, ["Cancelled"], None
        elif error:
            state, status, messages, out_dir = "failed", Status.FAILED, [error], None
        else:
            status, messages, out_dir = Status(result.status), result.messages, result.out_dir
            state = status.value if status in (Status.SUCCESS, Status.FAILED, Status.NEEDS_REVIEW) else "needs_review"
        text = "\n".join(messages) or _QUEUE_NAMES[state]
        self.db.finish_job(job["id"], state, status, messages, out_dir)
        self.progress.setFormat(_QUEUE_NAMES[state])
        self.log.appendPlainText(f"{Path(job['path']).stem} · {text}")
        self._refresh()

    def open_output(self):
        job = self._selected(self.queue_table)
        record = self.db.get_project(job["path"]) if job else None
        folder = (record["out_dir"] if record else None) or self.settings.output_dir
        if folder and Path(folder).is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(folder))
        else:
            self.statusBar().showMessage("Output folder is unavailable", 5000)

    def choose_audio(self):
        record = self.db.get_project(self.analysis.project.path) if self.analysis else None
        directory = (record["out_dir"] if record else None) or self.settings.output_dir
        filename, _ = QFileDialog.getOpenFileName(self, "Open audio preview", directory,
                                                   "Audio (*.wav *.flac *.mp3 *.aif *.aiff)")
        if filename:
            self.open_audio(Path(filename))

    def open_audio(self, path: Path):
        def completed(payload, error):
            if error:
                self.statusBar().showMessage(error, 7000)
                return
            self.preview_path = path
            self.waveform.set_audio(*payload)
            self.player.setSource(QUrl.fromLocalFile(str(path)))
            self.play_button.setEnabled(bool(self.waveform.duration))
            self._playback_position(0)

        if self._start(lambda *_: read_waveform(path), completed):
            self.player.stop()

    def toggle_audio(self):
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        elif self.preview_path:
            self.player.play()

    def _playback_state(self, state):
        self.play_button.setText("Pause" if state == QMediaPlayer.PlaybackState.PlayingState else "Play")

    def _playback_position(self, position):
        if self.preview_path:
            self.preview_info.setText(f"{self.preview_path.name}   {_elapsed(position)} / "
                                      f"{_elapsed(self.waveform.duration)}")

    def closeEvent(self, event: QCloseEvent):
        self.running_queue = False
        if self.worker:
            self.closing = True
            self.worker.cancelled.set()
            self.statusBar().showMessage("Waiting for the active job to finish…")
            event.ignore()
            return
        self.player.stop()
        super().closeEvent(event)


def main() -> int:
    if sys.platform == "win32":  # without its own ID the taskbar shows the Python icon when run from source
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("flploop.FLPloop")
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("FLPloop")
    app.setWindowIcon(QIcon(str(Path(__file__).with_name("logo.ico"))))
    data = app_data()
    db = Database(data / "catalog.sqlite3")
    try:
        window = MainWindow(db)
        window.show()
        return app.exec()
    finally:
        db.close()
