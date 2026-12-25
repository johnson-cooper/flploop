"""FLP -> validated loop pack."""
from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Callable

from . import __version__, audio
from .classify import classify
from .flp.project import _sha256 as load_hash
from .flp.project import load_project
from .flp.variant import build_variant
from .keydetect import detect_key
from .models import Analysis, Instrument, ProcessResult, Section, Segment, Settings, Status
from .naming import clean_tag, loop_name, project_folder_name, safe_filename, stem_filename, with_tag
from .render import fl
from .sample import isfile, relocate
from .section import activity, best_section_for, present, rank_sections

Progress = Callable[[str, float], None]


def find_projects(dirs: list[str]) -> list[Path]:
    found: dict[str, Path] = {}
    for root in dirs:
        base = Path(root)
        if base.is_file() and base.suffix.lower() == ".flp":
            found[str(base.resolve()).lower()] = base
            continue
        for folder, subdirs, files in os.walk(base):
            subdirs[:] = [d for d in subdirs if d.lower() not in ("backup", WORK_DIR)]
            for name in files:
                if name.lower().endswith(".flp"):
                    path = Path(folder, name)
                    found[str(path.resolve()).lower()] = path
    return sorted(found.values(), key=lambda p: str(p).lower())


def analyze(path: Path, settings: Settings, plugins: list, overrides: dict[str, str]) -> Analysis:
    info = load_project(path)
    instruments = classify(info, plugins, overrides)
    if settings.full_auto:
        decide_automatically(info, instruments)
    included = {i.channel_iid for i in instruments if i.include}
    key = detect_key(info, included)
    return Analysis(info, instruments, key, rank_sections(info, included, settings.music_bars))


def decide_automatically(info, instruments: list[Instrument]) -> None:
    """Full automation: settle what would otherwise wait for a tick.

    An unclear *synth channel* that plays notes is included (losing a part is worse than one extra stem).
    Unclear *audio* stays out: a consolidated clip only counts when it is obviously a melody.
    """
    kinds = {c.iid: c.kind for c in info.channels if c.enabled}
    played = activity(info, info.main_arrangement, {i.channel_iid for i in instruments})
    for inst in instruments:
        if (inst.status.value == "uncertain" and kinds.get(inst.channel_iid) == "instrument"
                and played[inst.channel_iid]):
            inst.include = True
            inst.reasons.append("Included automatically (full automation)")


def hold_reasons(review: list[str], full_auto: bool) -> tuple[list[str], list[str]]:
    """Split review items into (reasons to set the pack aside, notes to record only)."""
    if not full_auto:
        return review, []
    # wrong tempo or bar length means wrongly cut loops: no setting should publish those unnoticed
    held = [r for r in review if "TEMPO" in r or "TIMING" in r]
    return held, [r for r in review if r not in held]


# ---------------------------------------------------------------- helpers
def missing_samples(analysis: Analysis, channels: set[int], fl_exe: Path | None = None) -> list[str]:
    documents = [Path.home() / "Documents", Path.home() / "OneDrive" / "Documents"]
    roots = {"%flstudiouserdata%": [d / "Image-Line" / "FL Studio" for d in documents]}
    if fl_exe:
        roots["%flstudiofactorydata%"] = [fl_exe.parent]
    missing = []
    for ch in analysis.project.channels:
        if ch.iid not in channels or not ch.sample_path:
            continue
        text = os.path.expandvars(ch.sample_path)
        token = text.split("\\", 1)[0].lower()
        if token in roots:
            rest = text.split("\\", 1)[1]
            candidates = [root / rest for root in roots[token]]
        elif text.startswith("%"):
            continue  # a variable we cannot resolve: FL will, or will raise its own dialog
        else:
            candidates = [Path(text), Path(analysis.project.path).parent / text]
        if not any(isfile(c) for c in candidates) and not relocate(text):
            missing.append(f"{ch.name}: {ch.sample_path}")
    return missing


def display_project_name(path: str) -> str:
    """Project file name without the tempo/key tokens that the folder template adds back."""
    name = Path(path).stem
    cleaned = re.sub(r"(?i)\b\d{2,3}\s*bpm\b", " ", name)
    cleaned = re.sub(r"(?i)(?<![\w#])[a-g](#|b)?\s*(min|maj|minor|major)\b", " ", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" -_")
    return cleaned or name


def _names_taken(out_root: Path, sha256: str) -> set[str]:
    """Loop names already used in the library by a different project."""
    taken = set()
    for folder in (out_root, out_root / "_needs_review", out_root / "_failed"):
        for meta in folder.glob("*/metadata.json"):
            try:
                data = json.loads(meta.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if data.get("source_sha256") != sha256 and data.get("loop_name"):
                taken.add(data["loop_name"])
    return taken


def output_name(analysis: Analysis, settings: Settings, instruments: list[Instrument], title: str) -> str:
    project = analysis.project
    bpm = f"{project.tempo:g}"
    tag = clean_tag(settings.name_tag)
    name = project_folder_name(
        settings.name_template, name=title, project=display_project_name(project.path), bpm=bpm,
        key=analysis.key.label, producer=tag, tag=tag, date=date.today().isoformat(), uid=project.sha256[:8],
        plugins=", ".join(dict.fromkeys(i.plugin for i in instruments)))
    return with_tag(name, tag)


def _unique(path: Path) -> Path:
    candidate, n = path, 2
    while candidate.exists():
        candidate = path.with_name(f"{path.name} ({n})")
        n += 1
    return candidate


def _ordered(analysis: Analysis, instruments: list[Instrument], settings: Settings, section: Section) -> list:
    if settings.ordering == "channel":
        return sorted(instruments, key=lambda i: i.channel_iid)
    if settings.ordering == "name":
        return sorted(instruments, key=lambda i: (i.label.lower(), i.channel_iid))
    arr = next(a for a in analysis.project.arrangements if a.iid == section.arrangement)
    act = activity(analysis.project, section.arrangement, {i.channel_iid for i in instruments})
    tracks: dict[int, int] = {}
    for clip in arr.clips:
        if clip.kind == "pattern":
            for n in analysis.project.notes.get(clip.pattern, []):
                tracks[n.channel] = min(tracks.get(n.channel, 10_000), clip.track)
        elif clip.channel is not None:
            tracks[clip.channel] = min(tracks.get(clip.channel, 10_000), clip.track)
    # playlist order = top track first, as the producer laid it out
    return sorted(instruments, key=lambda i: (tracks.get(i.channel_iid, 10_000),
                                              min((a for a, _ in act[i.channel_iid]), default=0), i.channel_iid))


# ---------------------------------------------------------------- processing
WORK_DIR = ".flploop_work"


def _work_base(analysis: Analysis, settings: Settings) -> Path:
    """Where temporary project copies and raw renders go. Never the system drive unless nothing else exists."""
    fallback = Path(settings.output_dir).resolve() / WORK_DIR if settings.output_dir else fl.app_data() / "work"
    if settings.temp_location != "source":
        return fallback
    base = Path(analysis.project.path).resolve().parent / WORK_DIR
    try:
        base.mkdir(exist_ok=True)
        return base
    except OSError:  # read-only drive or folder
        return fallback


def process(analysis: Analysis, settings: Settings, section: Section | None = None,
            progress: Progress = lambda stage, fraction: None,
            cancelled: Callable[[], bool] = lambda: False) -> ProcessResult:
    messages: list[str] = []
    # temporary renders are large: keep them on the output drive, not on the system drive
    base = _work_base(analysis, settings)
    work = base / uuid.uuid4().hex[:12]
    try:
        return _process(analysis, settings, section, progress, cancelled, work, messages)
    except fl.Cancelled:
        return ProcessResult(Status.PENDING, None, messages + ["cancelled"])
    except Exception as exc:  # one bad project must never stop a batch
        return ProcessResult(Status.FAILED, None, messages + [f"{type(exc).__name__}: {exc}"])
    finally:
        shutil.rmtree(work, ignore_errors=True)
        with contextlib.suppress(OSError):
            base.rmdir()  # only succeeds when no other job is using it


def _process(analysis, settings, section, progress, cancelled, work: Path, messages: list[str]) -> ProcessResult:
    info = analysis.project
    review: list[str] = []  # anything here keeps the pack out of the "successful" folder
    if not settings.output_dir:
        raise ValueError("no output folder configured")
    out_root = Path(settings.output_dir).resolve()
    source = Path(info.path).resolve()
    included = [i for i in analysis.instruments if i.include]
    if not included:
        # most often the whole melody is one audio loop that has since been moved or deleted: say which
        unreadable = {i.channel_iid for i in analysis.instruments if any("could not be read" in r for r in i.reasons)}
        lost = missing_samples(analysis, unreadable)
        if lost:
            raise ValueError("the melody audio cannot be found: " + "; ".join(lost))
        raise ValueError("no melodic instruments are selected for this project")
    if section is None:
        if not analysis.sections:
            raise ValueError("the arrangement has no section containing the selected instruments")
        section = analysis.sections[0]
    length_ticks = section.bars * info.ticks_per_bar

    # which instruments sound in the chosen window
    act = activity(info, section.arrangement, {i.channel_iid for i in included})
    here = [i for i in included if present(act[i.channel_iid], section.start_tick, length_ticks)]
    elsewhere: dict[int, Section] = {}
    for inst in included:
        if inst in here or settings.skip_stems:
            continue
        other = best_section_for(info, inst.channel_iid, section) if settings.fill_absent else None
        if other:
            elsewhere[inst.channel_iid] = other
            messages.append(f"{inst.label}: taken from bar {other.start_tick // info.ticks_per_bar + 1} "
                            "(silent in the main section)")
        else:
            messages.append(f"{inst.label}: not exported, it does not play in bars "
                            f"{section.start_tick // info.ticks_per_bar + 1}-"
                            f"{section.start_tick // info.ticks_per_bar + section.bars}")
    if not here:
        raise ValueError("none of the selected instruments play in the chosen section")
    stems = _ordered(analysis, here + [i for i in included if i.channel_iid in elsewhere], settings, section)

    for inst in analysis.instruments:
        # a channel with nothing in the playlist is simply not part of the beat: no need to flag it
        heard = activity(info, section.arrangement, {inst.channel_iid})[inst.channel_iid]
        if inst.status.value == "uncertain" and not inst.include and heard:
            review.append(f"uncertain instrument left out: {inst.label}")
    review += [w for w in info.warnings if "TEMPO" in w or "TIMING" in w or "layer" in w]
    messages += [w for w in info.warnings if w not in review]
    review += [f"plugin not installed: {i.label} ({i.plugin})" for i in stems if i.installed is False]

    exe = fl.pick_installation(info.fl_version, settings.fl_path)
    if settings.full_auto:
        # a part whose plugin or sample is gone cannot sound right: leave that stem out instead of asking
        for inst in list(stems):
            if inst.installed is False or missing_samples(analysis, {inst.channel_iid}, exe):
                stems.remove(inst)
                if inst in here:
                    here.remove(inst)
                messages.append(f"{inst.label}: left out, its plugin or sample is missing")
        if not here:
            raise ValueError("no exportable instrument: plugins or samples are missing")
    review += [f"missing sample - {m}" for m in missing_samples(analysis, {i.channel_iid for i in stems}, exe)]

    seconds_per_bar = 60.0 / info.tempo * 4 * info.numerator / info.denominator
    music_seconds = section.bars * seconds_per_bar
    # FL, its plugins and the page file live on the system drive; running it dry crashes renders
    system = os.environ.get("SystemDrive", "C:") + "\\"
    if shutil.disk_usage(system).free < settings.min_free_gb * 1e9:
        raise OSError(f"only {shutil.disk_usage(system).free / 1e9:.1f} GB free on {system}: free some space "
                      "before rendering (FL Studio and its plugins need it)")
    needed = int((len(stems) + 1) * (2.5 * music_seconds) * settings.sample_rate * 8 * 2)
    out_root.mkdir(parents=True, exist_ok=True)
    for folder in (out_root, work.parent):
        folder.mkdir(parents=True, exist_ok=True)
        free = shutil.disk_usage(folder).free
        if free < needed + settings.min_free_gb * 1e9:
            raise OSError(f"not enough free space on {folder.anchor} ({free / 1e9:.1f} GB free)")

    # 1. temporary variants
    progress("Preparing temporary project copies", 0.02)
    variants, renders = work / "variants", work / "renders"
    dry = set() if settings.master_processing else {0}
    jobs = {"full": ({i.channel_iid for i in here}, section)}
    for inst in [] if settings.skip_stems else stems:
        jobs[f"stem_{inst.channel_iid:04d}"] = ({inst.channel_iid}, elsewhere.get(inst.channel_iid, section))
    for name, (solo, window) in jobs.items():
        extra = {c.insert for c in info.channels if c.iid in solo} if settings.dry_stems and name != "full" else set()
        result = build_variant(source, variants / f"{name}.flp", info, window, solo, dry | extra,
                               repeat_short=settings.short_project_mode == "repeat")
        messages += [w for w in result.warnings if w not in messages]

    # samples referenced relative to the project folder must travel with the temporary copies
    for ch in info.channels:
        if ch.sample_path and not ch.sample_path.startswith("%") and not Path(ch.sample_path).is_absolute():
            original, copy = source.parent / ch.sample_path, variants / ch.sample_path
            if original.is_file() and copy.resolve().is_relative_to(work.resolve()):
                copy.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(original, copy)
            elif original.is_file():
                review.append(f"sample path leaves the project folder: {ch.sample_path}")

    # 2. render in FL Studio
    progress("Rendering in FL Studio", 0.05)
    outcome = fl.render_folder(
        exe, variants, renders, settings.render_timeout, cancelled,
        lambda done, total: progress(f"Rendering {done + 1} of {total}", 0.05 + 0.8 * done / total),
        work / "diagnostics", max_seconds=2.5 * music_seconds + 15, sample_rate=settings.sample_rate,
        min_seconds=(2 if settings.tail_mode == "wrap" else 1) * music_seconds - 0.01)
    if outcome.crashes:
        messages.append(f"FL Studio crashed {outcome.crashes} time(s) during this project")
    if "full" in outcome.failed:
        raise RuntimeError("FL Studio could not render the full melody"
                           + (" (it kept crashing)" if outcome.crashes else ""))
    for inst in list(stems):
        if f"stem_{inst.channel_iid:04d}" in outcome.failed:
            stems.remove(inst)
            review.append(f"{inst.label}: would not render, left out")
    if outcome.missing_plugin_dialogs:
        used = {c.insert for c in info.channels if c.iid in {i.channel_iid for i in stems}}
        gone = [f"{name} on mixer insert {insert}" + ("" if insert in used else " (no exported instrument is on it)")
                for insert, name, path in info.effects if path and not Path(os.path.expandvars(path)).exists()]
        review.append("FL Studio reported a missing plugin while loading: "
                      + ("; ".join(dict.fromkeys(gone)) or "see the diagnostics screenshot"))

    if outcome.exit_code not in (0, None):
        messages.append(f"FL Studio exit code {outcome.exit_code}")

    # 3. slice, assemble, validate
    progress("Assembling loops", 0.88)
    spec = settings.spec
    ext = spec.container.lower()
    frames = audio.bar_frames(section.bars, info.tempo, info.numerator, info.denominator, spec.sample_rate)
    if settings.keep_flp_name:
        title = safe_filename(source.stem)[:80].rstrip(" .")  # bounded: it repeats in folder and file names
        name, prefix = with_tag(title, settings.name_tag), f"{title} - "
    else:
        title = loop_name(info.sha256, _names_taken(out_root, info.sha256))
        name, prefix = output_name(analysis, settings, stems, title), ""
    pack = work / "pack"
    (pack / "Stems").mkdir(parents=True)

    def cut(job: str, target: Path) -> float:
        raw, _ = audio.load(outcome.outputs[job])
        needed_frames = 2 * frames if settings.tail_mode == "wrap" else frames
        if len(raw) < needed_frames - 2:  # slicing would silently pad an unfinished render with silence
            raise RuntimeError(f"incomplete render of {job}: {len(raw)} of {needed_frames} frames")
        audio.extract_loop(outcome.outputs[job], target, frames, spec, settings.tail_mode)
        samples, _ = audio.load(target)
        peak = float(abs(raw[frames:2 * frames]).max()) if len(raw) > frames else 0.0
        if peak > 1.0 and spec.subtype != "FLOAT":
            review.append(f"{target.name}: peaks at {peak:.2f} and clips in {spec.subtype}")
        return float(abs(samples).max())

    full_path = pack / with_tag(f"{prefix}Full Melody.{ext}", settings.name_tag)
    if cut("full", full_path) == 0.0:
        review.append("the full melody render is silent")
    parts: list[tuple[str, str, Path]] = []
    if settings.full_melody_first:
        parts.append(("Full Melody", "full", full_path))
    exported: list[tuple[Instrument, Path]] = []
    for inst in [] if settings.skip_stems else stems:
        target = pack / "Stems" / with_tag(prefix + stem_filename(len(exported) + 1, inst, ext), settings.name_tag)
        if cut(f"stem_{inst.channel_iid:04d}", target) == 0.0:
            target.unlink()
            review.append(f"{inst.label}: rendered silent, left out")
            continue
        parts.append((inst.label, "stem", target))
        exported.append((inst, target))
    if not exported and not settings.skip_stems:
        raise ValueError("every instrument rendered silent")

    combined = pack / f"{safe_filename(name)}.{ext}"
    if combined.name.lower() == full_path.name.lower():  # a template must not collide with the full melody
        combined = pack / f"{safe_filename(name)} - Loop Pack.{ext}"
    if settings.skip_stems:
        # the loop itself, untouched: no edge fades or silence, so it repeats seamlessly
        shutil.copyfile(full_path, combined)
        segments = [Segment("Full Melody", "full", 0, frames)]
    else:
        segments = audio.build_combined(parts, combined, spec, info.tempo, info.numerator, info.denominator,
                                        section.bars, settings.silence_bars, settings.trailing_silence)
    quality = audio.validate(combined, [p for _, p in exported], segments, spec)
    # a waveform step at a stem's loop point is worth telling the producer, not worth holding the pack back
    for warning in quality.get("warnings", []):
        (messages if "loop boundary" in warning else review).append(warning)

    if not settings.export_stems or settings.skip_stems:
        shutil.rmtree(pack / "Stems")
    if not settings.export_full_melody or settings.skip_stems:  # the named file already is the full melody
        full_path.unlink()

    if settings.export_mp3 or settings.mp3_only:
        progress("Encoding MP3 files", 0.95)
        for master in sorted(pack.rglob(f"*.{ext}")):
            relative = master.relative_to(pack).with_suffix(".mp3")
            try:
                if settings.mp3_only:  # no masters to sit beside: the MP3s take their place
                    audio.export_mp3(master, pack / relative)
                    master.unlink()
                else:
                    audio.export_mp3(master, pack / "MP3" / relative)
            except (ValueError, OSError, RuntimeError) as exc:
                review.append(f"MP3 failed for {master.name}: {exc}")  # the WAV stays

    # 4. originals untouched?
    if load_hash(source) != info.sha256:
        quality.setdefault("errors", []).append("source project changed during processing")
        quality["ok"] = False

    review, notes = hold_reasons(review, settings.full_auto)
    messages += notes
    status = Status.FAILED if not quality.get("ok") else Status.NEEDS_REVIEW if review else Status.SUCCESS
    folder = {Status.SUCCESS: out_root, Status.NEEDS_REVIEW: out_root / "_needs_review",
              Status.FAILED: out_root / "_failed"}[status]
    destination = _unique(folder / name)

    metadata = {
        "app_version": __version__, "loop_name": title, "processed_at": datetime.now().isoformat(timespec="seconds"),
        "source": str(source), "source_sha256": info.sha256, "fl_version": info.fl_version, "renderer": str(exe),
        "tempo": info.tempo, "time_signature": f"{info.numerator}/{info.denominator}",
        "key": {"label": analysis.key.label, "confidence": analysis.key.confidence, "source": analysis.key.source},
        "section": {"arrangement": section.arrangement, "start_bar": section.start_tick // info.ticks_per_bar + 1,
                    "bars": section.bars, "reasons": section.reasons},
        "instruments": [{"channel": i.channel_iid, "label": i.label, "plugin": i.plugin, "role": i.role,
                         "status": i.status.value, "included": i.include, "reasons": i.reasons}
                        for i in analysis.instruments],
        "segments": [vars(s) for s in segments], "settings": settings.to_dict(),
        "status": status.value, "review": review, "messages": messages, "quality": quality,
    }
    (pack / "metadata.json").write_text(json.dumps(metadata, indent=2, default=str), encoding="utf-8")
    for shot in outcome.screenshots:
        (pack / "diagnostics").mkdir(exist_ok=True)
        shutil.copy2(shot, pack / "diagnostics" / shot.name)

    folder.mkdir(parents=True, exist_ok=True)
    shutil.move(str(pack), str(destination))
    progress("Done", 1.0)
    return ProcessResult(status, destination, review + messages + quality.get("errors", []), quality, segments)
