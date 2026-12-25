"""Shared data contract between all modules. Plain dataclasses, no behaviour beyond trivia.

Ownership: this file is edited by the lead agent only.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path


class Melodic(str, Enum):
    CONFIRMED_MELODY = "confirmed_melody"
    PROBABLE_MELODY = "probable_melody"
    UNCERTAIN = "uncertain"
    PROBABLE_PERCUSSION = "probable_percussion"
    CONFIRMED_PERCUSSION = "confirmed_percussion"


class Status(str, Enum):
    PENDING = "pending"
    ANALYZED = "analyzed"
    PROCESSING = "processing"
    SUCCESS = "success"
    NEEDS_REVIEW = "needs_review"
    FAILED = "failed"


@dataclass
class Note:
    channel: int
    position: int  # ticks, relative to pattern start
    length: int  # ticks; 0 means a step-sequencer hit
    key: int  # MIDI-like note number, FL C5 == 60
    velocity: int


@dataclass
class Channel:
    iid: int
    name: str
    kind: str  # "instrument" | "sampler" | "audio_clip" | "automation" | "layer"
    plugin_name: str | None  # VST name (e.g. "Serum2") or native generator name ("FL Keys")
    plugin_vendor: str | None
    plugin_path: str | None
    internal_name: str | None  # "Fruity Wrapper" for VSTs
    insert: int  # mixer insert, 0 == master
    enabled: bool
    sample_path: str | None = None
    insert_name: str | None = None


@dataclass
class Clip:
    position: int  # ticks from arrangement start
    length: int  # ticks
    track: int  # 1-based playlist track
    kind: str  # "pattern" | "channel" (audio or automation clip)
    pattern: int | None
    channel: int | None
    muted: bool
    track_enabled: bool
    start_offset: float = -1.0  # raw FL value; -1 means none
    end_offset: float = -1.0


@dataclass
class Arrangement:
    iid: int
    name: str
    clips: list[Clip] = field(default_factory=list)


@dataclass
class ProjectInfo:
    path: str
    sha256: str
    fl_version: str
    tempo: float
    ppq: int
    numerator: int
    denominator: int
    channels: list[Channel]
    notes: dict[int, list[Note]]  # pattern number -> notes
    pattern_names: dict[int, str]
    arrangements: list[Arrangement]
    main_arrangement: int  # iid of the arrangement used for section selection
    warnings: list[str] = field(default_factory=list)
    effects: list[tuple[int, str, str]] = field(default_factory=list)  # VST effects: (insert, name, path)

    @property
    def ticks_per_bar(self) -> int:
        return self.ppq * 4 * self.numerator // self.denominator


@dataclass
class PluginRecord:
    name: str
    path: str | None
    format: str  # "vst2" | "vst3" | "native"
    kind: str  # "instrument" | "effect" | "unknown"
    vendor: str | None = None
    version: str | None = None
    uid: str | None = None
    category: str | None = None
    aliases: list[str] = field(default_factory=list)
    available: bool = True
    source: str = ""  # "fl_database" | "filesystem" | "moduleinfo" | ...


@dataclass
class Instrument:
    channel_iid: int
    label: str  # human label for filenames, e.g. "Serum 2 - SHBX LEAD"
    plugin: str  # normalised plugin display name, e.g. "Serum 2"
    role: str  # "lead" | "pad" | "keys" | "bass" | "pluck" | "strings" | "fx" | "vocal" | "melody" | "drum" | "tag"
    status: Melodic
    confidence: float  # 0..1
    reasons: list[str] = field(default_factory=list)
    include: bool = False
    installed: bool | None = None  # None == could not be determined


@dataclass
class KeyEstimate:
    tonic: str  # "C", "C#", ... "B"; "?" if unknown
    mode: str  # "major" | "minor" | "dorian" | "phrygian" | ... | "unknown"
    confidence: float  # 0..1
    source: str = "notes"  # "notes" | "filename" | "manual"
    alternatives: list[str] = field(default_factory=list)

    @property
    def label(self) -> str:
        if self.tonic == "?":
            return "Unknown Key"
        name = f"{self.tonic} {self.mode.title()}"
        return name if self.confidence >= 0.55 else f"{name} (uncertain)"


@dataclass
class Section:
    arrangement: int
    start_tick: int
    bars: int
    score: float
    reasons: list[str] = field(default_factory=list)


@dataclass
class AudioSpec:
    sample_rate: int = 44100
    subtype: str = "PCM_24"  # "PCM_16" | "PCM_24" | "FLOAT"
    container: str = "WAV"  # "WAV" | "FLAC" (FLAC cannot hold FLOAT)


@dataclass
class Segment:
    label: str
    kind: str  # "full" | "stem" | "silence"
    start_frame: int
    frames: int


@dataclass
class Settings:
    fl_path: str = ""  # empty == auto-detect
    source_dirs: list[str] = field(default_factory=list)
    output_dir: str = ""
    vst_dirs: list[str] = field(default_factory=list)
    sample_rate: int = 44100
    subtype: str = "PCM_24"
    container: str = "WAV"
    music_bars: int = 8
    silence_bars: int = 8
    full_melody_first: bool = True
    trailing_silence: bool = False
    export_full_melody: bool = True
    export_stems: bool = True
    tail_mode: str = "wrap"  # "cut" | "wrap"
    master_processing: bool = True  # keep the master chain, so loops sound like the beat
    dry_stems: bool = False  # bypass each stem's own insert effects
    fill_absent: bool = True  # take instruments missing from the chosen section from their own 8 bars
    short_project_mode: str = "pad"  # "pad" | "repeat"
    ordering: str = "playlist"  # "playlist" | "channel" | "name"
    skip_stems: bool = False  # render only the full melody: one seamless loop per beat, much faster
    full_auto: bool = False  # never hold a pack for review; decide everything without asking
    name_tag: str = ""  # added to every folder and file name, e.g. "@yourname"
    name_template: str = "{name} - {bpm} BPM - {key}"  # {name} is generated
    temp_location: str = "source"  # "source": .flploop_work beside each FLP (deleted after); "output"
    keep_flp_name: bool = False  # name packs and files after the project file, not a generated loop name
    mp3_only: bool = False  # keep only the 320 kbps files; WAV is used while cutting, then dropped
    export_mp3: bool = False  # extra 320 kbps copies; WAV/FLAC stay the masters
    render_timeout: int = 600  # seconds
    min_free_gb: float = 2.0

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def spec(self) -> AudioSpec:
        return AudioSpec(self.sample_rate, self.subtype, self.container)


@dataclass
class Analysis:
    project: ProjectInfo
    instruments: list[Instrument]
    key: KeyEstimate
    sections: list[Section]  # best first


@dataclass
class ProcessResult:
    status: Status
    out_dir: Path | None
    messages: list[str] = field(default_factory=list)
    report: dict = field(default_factory=dict)
    segments: list[Segment] = field(default_factory=list)
