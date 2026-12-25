"""Settings controls for the desktop app."""
from copy import deepcopy

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox,
    QHBoxLayout, QLineEdit, QPlainTextEdit, QPushButton, QScrollArea, QSpinBox,
    QVBoxLayout, QWidget,
)
from PySide6.QtCore import Signal

from ..models import Settings


class SettingsPage(QScrollArea):
    saved = Signal(object)

    def __init__(self, settings: Settings):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self._settings = deepcopy(settings)
        self._controls = {}
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 12, 0)
        self.setWidget(body)

        def group(title):
            panel = QGroupBox(title)
            layout.addWidget(panel)
            return QFormLayout(panel)

        folders = group("Project and plugin locations")
        self._path(folders, "Source folders", "source_dirs", multiple=True)
        self._path(folders, "Output folder", "output_dir")
        self._path(folders, "FL Studio executable", "fl_path", executable=True)
        self._path(folders, "Additional VST folders", "vst_dirs", multiple=True)

        audio = group("Audio and arrangement")
        self._choices(audio, "Sample rate", "sample_rate", [44100, 48000, 88200, 96000, 192000])
        self._choices(audio, "Container", "container", ["WAV", "FLAC"])
        self._choices(audio, "Bit depth", "subtype", ["PCM_16", "PCM_24", "FLOAT"])
        self._number(audio, "Music bars", "music_bars", 1, 128)
        self._number(audio, "Silence bars", "silence_bars", 0, 128)
        self._choices(audio, "Tail mode", "tail_mode", ["wrap", "cut"])
        self._choices(audio, "Short projects", "short_project_mode", ["pad", "repeat"])
        self._choices(audio, "Stem ordering", "ordering", ["playlist", "channel", "name"])
        self._choices(audio, "Temporary renders (beside FLPs or output)", "temp_location", ["source", "output"])
        self._check(audio, "Export separate full melody file", "export_full_melody")
        self._check(audio, "Start combined audio with full melody", "full_melody_first")
        self._check(audio, "Export separate stem files", "export_stems")
        self._check(audio, "Full automation: never hold packs for review", "full_auto")
        self._check(audio, "Skip stems: full melody loop only (much faster)", "skip_stems")
        self._check(audio, "Trailing silence", "trailing_silence")
        self._check(audio, "Also export MP3 copies (320 kbps, not sample-accurate)", "export_mp3")
        self._check(audio, "MP3 only: save no WAV/FLAC files", "mp3_only")
        self._check(audio, "Keep FLP names (no generated name, BPM or key)", "keep_flp_name")
        self._check(audio, "Keep master processing", "master_processing")
        self._check(audio, "Bypass insert effects on individual stems", "dry_stems")
        self._check(audio, "Fill absent stems from other sections", "fill_absent")

        exports = group("Export names and limits")
        self._line(exports, "Name added to every file", "name_tag")
        self._line(exports, "Folder name template", "name_template")
        self._controls["name_template"].setToolTip(
            "{name} (auto-generated), {project}, {bpm}, {key}, {tag}, {date}, {uid}, {plugins}"
        )
        self._number(exports, "Render timeout (seconds)", "render_timeout", 1, 86400)
        self._number(exports, "Minimum free space (GB)", "min_free_gb", 0.0, 4096.0)
        save = QPushButton("Save settings")
        save.setProperty("primary", True)
        save.clicked.connect(self._save)
        layout.addWidget(save)
        layout.addStretch()
        self._controls["container"].currentTextChanged.connect(self._update_formats)
        self._update_formats()

    def _path(self, form, label, key, multiple=False, executable=False):
        value = getattr(self._settings, key)
        field = QPlainTextEdit("\n".join(value)) if multiple else QLineEdit(value)
        if multiple:
            field.setMaximumHeight(68)
            field.setPlaceholderText("One folder per line")
        button = QPushButton("Browse…")
        row = QHBoxLayout()
        row.addWidget(field, 1)
        row.addWidget(button)
        if multiple:
            clear = QPushButton("Clear")
            clear.clicked.connect(field.clear)
            row.addWidget(clear)

        def browse():
            if executable:
                result, _ = QFileDialog.getOpenFileName(self, label, field.text(), "Programs (*.exe)")
            else:
                result = QFileDialog.getExistingDirectory(self, label, "" if multiple else field.text())
            if result:
                if multiple:
                    folders = field.toPlainText().splitlines()
                    if result not in folders:
                        field.appendPlainText(result)
                else:
                    field.setText(result)

        button.clicked.connect(browse)
        self._controls[key] = field
        form.addRow(label, row)

    def _line(self, form, label, key):
        field = QLineEdit(getattr(self._settings, key))
        self._controls[key] = field
        form.addRow(label, field)

    def _number(self, form, label, key, minimum, maximum):
        field = QDoubleSpinBox() if isinstance(minimum, float) else QSpinBox()
        field.setRange(minimum, maximum)
        field.setValue(getattr(self._settings, key))
        self._controls[key] = field
        form.addRow(label, field)

    def _check(self, form, label, key):
        field = QCheckBox(label)
        field.setChecked(getattr(self._settings, key))
        self._controls[key] = field
        form.addRow(field)

    def _choices(self, form, label, key, options):
        field = QComboBox()
        current = getattr(self._settings, key)
        if current not in options:
            options = [current, *options]
        for option in options:
            field.addItem(str(option), option)
        field.setCurrentIndex(field.findData(current))
        self._controls[key] = field
        form.addRow(label, field)

    def _update_formats(self):
        subtype = self._controls["subtype"]
        supports_float = self._controls["container"].currentData() == "WAV"
        index = subtype.findData("FLOAT")
        subtype.model().item(index).setEnabled(supports_float)
        if not supports_float and subtype.currentData() == "FLOAT":
            subtype.setCurrentIndex(subtype.findData("PCM_24"))

    def _save(self):
        settings = Settings()
        for key, field in self._controls.items():
            if isinstance(field, QPlainTextEdit):
                value = list(dict.fromkeys(line.strip() for line in field.toPlainText().splitlines() if line.strip()))
            elif isinstance(field, QLineEdit):
                value = field.text().strip()
            elif isinstance(field, QComboBox):
                value = field.currentData()
            elif isinstance(field, QCheckBox):
                value = field.isChecked()
            else:
                value = field.value()
            setattr(settings, key, value)
        self._settings = deepcopy(settings)
        self.saved.emit(settings)
