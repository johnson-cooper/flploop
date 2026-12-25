"""Timeline and waveform widgets for the project inspector."""
from pathlib import Path

import numpy as np
import soundfile as sf
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from ..audio import bar_frames
from ..models import Instrument, ProjectInfo, Section, Segment, Settings
from ..section import activity, best_section_for, present


def preview_segments(project: ProjectInfo, instruments: list[Instrument], settings: Settings,
                     section: Section | None) -> list[Segment]:
    if section is None:
        return []
    selected = {item.channel_iid: item for item in instruments if item.include}
    spans = activity(project, section.arrangement, set(selected))
    length = section.bars * project.ticks_per_bar
    playing = {iid for iid, intervals in spans.items() if present(intervals, section.start_tick, length)}
    if not playing:
        return []
    if settings.skip_stems:
        end = bar_frames(section.bars, project.tempo, project.numerator, project.denominator, settings.sample_rate)
        return [Segment("Full melody", "full", 0, end)]
    if settings.fill_absent:
        playing.update(iid for iid in selected.keys() - playing if best_section_for(project, iid, section))

    if settings.ordering == "name":
        ordered = sorted(playing, key=lambda iid: (selected[iid].label.casefold(), iid))
    elif settings.ordering == "channel":
        ordered = sorted(playing)
    else:
        arrangement = next(item for item in project.arrangements if item.iid == section.arrangement)
        tracks = dict.fromkeys(playing, 10_000)
        for clip in arrangement.clips:
            channel_ids = (
                (note.channel for note in project.notes.get(clip.pattern, ()))
                if clip.kind == "pattern" else (clip.channel,)
            )
            for iid in channel_ids:
                if iid in tracks:
                    tracks[iid] = min(tracks[iid], clip.track)
        ordered = sorted(playing, key=lambda iid: (tracks[iid], min(start for start, _ in spans[iid]), iid))
    labels = [("Full melody", "full")] if settings.full_melody_first else []
    labels.extend((selected[iid].label, "stem") for iid in ordered)

    segments = []
    bars = cursor = 0
    for index, (label, kind) in enumerate(labels):
        bars += settings.music_bars
        boundary = bar_frames(bars, project.tempo, project.numerator, project.denominator, settings.sample_rate)
        segments.append(Segment(label, kind, cursor, boundary - cursor))
        cursor = boundary
        if settings.silence_bars and (index < len(labels) - 1 or settings.trailing_silence):
            bars += settings.silence_bars
            boundary = bar_frames(bars, project.tempo, project.numerator, project.denominator, settings.sample_rate)
            segments.append(Segment("Silence", "silence", cursor, boundary - cursor))
            cursor = boundary
    return segments


class Timeline(QWidget):
    def __init__(self):
        super().__init__()
        self.segments: list[Segment] = []
        self.setMinimumHeight(40)
        self.setAccessibleName("Loop timeline")

    def set_segments(self, segments: list[Segment], rate: int):
        self.segments = segments
        self.setToolTip("\n".join(f"{item.label} · {item.frames / rate:.2f} s" for item in segments))
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#141b26"))
            painter.drawRoundedRect(self.rect(), 6, 6)
            total = sum(segment.frames for segment in self.segments)
            if not total:
                painter.setPen(QColor("#a3adbf"))
                painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No segments")
                return
            colors = {"full": "#62e5ba", "stem": "#98aaff", "silence": "#2a3446"}
            for segment in self.segments:
                left = round(segment.start_frame / total * self.width())
                right = round((segment.start_frame + segment.frames) / total * self.width())
                if right - left <= 2:
                    continue
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(colors[segment.kind]))
                painter.drawRoundedRect(left, 5, right - left - 2, self.height() - 10, 5, 5)


def read_waveform(path: Path, limit: int = 900) -> tuple[np.ndarray, int]:
    """Reduce a local audio file to a bounded envelope for the preview."""
    with sf.SoundFile(path) as handle:
        count = len(handle)
        if not count:
            return np.empty((0, 2)), 0
        frames_per_bin = max(1, (count + limit - 1) // limit)
        envelope = []
        for _ in range(0, count, frames_per_bin * 16):
            samples = handle.read(frames_per_bin * 16, dtype="float32", always_2d=True)
            for offset in range(0, len(samples), frames_per_bin):
                part = samples[offset:offset + frames_per_bin]
                envelope.append((float(np.min(part)), float(np.max(part))))
        return np.nan_to_num(np.asarray(envelope)), round(1000 * count / handle.samplerate)


class Waveform(QWidget):
    seek = Signal(int)

    def __init__(self):
        super().__init__()
        self.envelope = np.empty((0, 2))
        self.duration = 0
        self.position = 0
        self.setMinimumHeight(68)
        self.setAccessibleName("Audio waveform")

    def set_audio(self, envelope: np.ndarray, duration: int):
        self.envelope, self.duration = envelope, duration
        self.set_position(0)

    def set_position(self, position: int):
        self.position = position
        self.update()

    def mousePressEvent(self, event):
        if self.duration:
            fraction = max(0.0, min(1.0, event.position().x() / max(1, self.width())))
            self.seek.emit(round(fraction * self.duration))

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#141b26"))
            painter.drawRoundedRect(self.rect(), 6, 6)
            if not len(self.envelope):
                painter.setPen(QColor("#a3adbf"))
                painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Open an exported audio file")
                return
            midpoint = self.height() // 2
            amplitude = midpoint - 6
            painter.setPen(QPen(QColor("#578d90"), 1))
            for x in range(self.width()):
                start = x * len(self.envelope) // self.width()
                end = max(start + 1, (x + 1) * len(self.envelope) // self.width())
                part = self.envelope[start:end]
                low = max(-1, min(0, float(np.min(part[:, 0]))))
                high = min(1, max(0, float(np.max(part[:, 1]))))
                painter.drawLine(x, midpoint - round(high * amplitude), x, midpoint - round(low * amplitude))
            if self.duration:
                cursor = min(self.width() - 1, round(self.position / self.duration * self.width()))
                painter.setPen(QPen(QColor("#62e5ba"), 2))
                painter.drawLine(cursor, 2, cursor, self.height() - 2)
