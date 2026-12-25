# FLPloop - agent guide

Windows desktop app (Python 3.12 + PySide6) that turns a folder of FL Studio beats into melody loop packs.
Run Python with `.venv\Scripts\python.exe`. Tests: `.venv\Scripts\python.exe -m pytest -q`.

## Hard rules
- Source FLPs, samples, plugins and presets are **read-only**. All work happens on copies under a temp work dir.
- Test projects are a private folder of FLPs, treated as read-only.
- Never execute plugin DLLs to classify them. Never download plugins. No network calls from the app.
- Only the lead agent launches FL Studio (one instance at a time, no parallel renders).
- Most real projects contain only a finished beat. The `loop` arrangement present in the test projects is an
  answer key for classification only; product logic must never depend on it.

## Ownership (do not edit the other agent's files)
| Lead (Claude) | Secondary (Codex) |
| --- | --- |
| `flploop/models.py`, `flploop/flp/`, `flploop/render/`, `flploop/pipeline.py`, `flploop/section.py`, `flploop/__main__.py`, docs | `flploop/plugins.py`, `flploop/classify.py`, `flploop/keydetect.py`, `flploop/audio.py`, `flploop/naming.py`, `flploop/db.py`, `flploop/ui/`, `tests/test_<those modules>.py` |

Need a change in the other side's file? Ask the coordinator; do not edit it.

## Module contracts (types in `flploop/models.py`)

```python
# plugins.py
discover_plugins(extra_dirs: list[str] = (), fl_user_dirs: list[str] | None = None) -> list[PluginRecord]
match_plugin(channel: Channel, plugins: list[PluginRecord]) -> PluginRecord | None
display_name(channel: Channel) -> str          # "Serum2" -> "Serum 2", "TRITON_Extreme" -> "TRITON Extreme"

# classify.py
classify(project: ProjectInfo, plugins: list[PluginRecord], overrides: dict[str, str]) -> list[Instrument]
    # one Instrument per sound-producing channel (not automation). overrides: {override_key(channel): Melodic value}
override_key(channel: Channel) -> str          # stable across projects (plugin/sample + channel name)

# keydetect.py
detect_key(project: ProjectInfo, channel_iids: set[int]) -> KeyEstimate
    # notes analysis; a key written in the filename ("150bpm b min") is strong evidence

# audio.py
bar_frames(bars: float, tempo: float, numerator: int, denominator: int, sample_rate: int) -> int   # round once from 0
load(path) -> (float32 ndarray [frames,2], sample_rate)
extract_loop(render: Path, out: Path, frames: int, spec: AudioSpec, tail_mode: str) -> None
    # render contains the section played TWICE back to back (plus any tail). "cut": take [0:frames].
    # "wrap": take [frames:2*frames] (first pass's tail lands naturally). Short input is zero padded.
    # No normalisation, no resampling (mismatched sample_rate raises).
assemble(parts: list[tuple[str, str, Path]], out: Path, music_frames_for: Callable[[int], int], spec) -> list[Segment]
    # see signature note below
build_combined(parts, out, spec, tempo, numerator, denominator, music_bars, silence_bars, trailing_silence) -> list[Segment]
    # parts = [(label, kind "full"|"stem", path)]. Boundaries are computed from cumulative bar counts
    # (no accumulated rounding). Silence is exact zeros. (You may skip `assemble` and only provide build_combined.)
validate(combined: Path, stems: list[Path], segments: list[Segment], spec: AudioSpec) -> dict
    # {"ok": bool, "errors": [...], "warnings": [...], "stats": {...}}
    # header/rate/subtype/channels/length, exact-zero silence, clipping, silent stems, duplicate stems, clicks

# naming.py
safe_filename(text: str) -> str                # Windows-safe, keeps unicode, bounded length
project_folder_name(template: str, **fields) -> str   # fields: project,bpm,key,producer,date,uid,plugins
stem_filename(index: int, instrument: Instrument, ext: str) -> str   # "01 - Serum 2 - Lead.wav"

# db.py
class Database(path):  # sqlite, thread-safe (one connection per thread or a lock)
    settings load/save, project upsert by path+sha256 (incremental rescan), cached Analysis summary as JSON,
    status/messages/out_dir per project, persistent queue (enqueue/next/mark/recover_interrupted),
    classification overrides, plugin cache, duplicate detection by sha256 and by melody fingerprint

# pipeline.py  (lead; the UI codes against this)
find_projects(dirs: list[str]) -> list[Path]                       # recursive, skips Backup folders
analyze(path: Path, settings: Settings, plugins: list[PluginRecord], overrides: dict[str, str]) -> Analysis
process(analysis: Analysis, settings: Settings,
        section: Section | None = None,
        progress: Callable[[str, float], None] = ..., cancelled: Callable[[], bool] = ...) -> ProcessResult
```
`analyze` respects `Instrument.include`; the UI toggles it on the returned object before calling `process`.

## Facts established so far
- `pyflp-community` 2.4.1 parses FL 26.1.6 projects (channels, VST identity, notes, arrangements, mixer).
- FL Studio 2026 command-line render (`/R /Ewav /O...`) works; a modal "Problems loading the project" dialog
  blocks it when a plugin is missing.
