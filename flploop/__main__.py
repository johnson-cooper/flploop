"""python -m flploop [gui] | scan DIR... | run DIR... --out DIR"""
from __future__ import annotations

import argparse
import sys

from . import pipeline
from .models import Settings, Status
from .plugins import discover_plugins


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:
            stream.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(prog="flploop")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("gui")
    for name in ("scan", "run"):
        p = sub.add_parser(name)
        p.add_argument("paths", nargs="+")
        p.add_argument("--vst-dir", action="append", default=[])
        if name == "run":
            p.add_argument("--out", required=True)
            p.add_argument("--same-section-only", action="store_true")
            p.add_argument("--no-master", action="store_true")
            p.add_argument("--mp3", action="store_true")
            p.add_argument("--keep-names", action="store_true", help="name files after the FLP")
            p.add_argument("--mp3-only", action="store_true", help="keep MP3 files only, no WAV")
            p.add_argument("--no-stems", action="store_true", help="full melody loop only")
            p.add_argument("--auto", action="store_true", help="full automation: hold nothing for review")
            p.add_argument("--tag", default="", help="name added to every file")
            p.add_argument("--limit", type=int, default=0)
    args = parser.parse_args(argv)

    if args.command in (None, "gui"):
        from .ui.app import main as gui
        return gui()

    settings = Settings(vst_dirs=args.vst_dir)
    if args.command == "run":
        settings.output_dir, settings.fill_absent = args.out, not args.same_section_only
        settings.master_processing, settings.export_mp3 = not args.no_master, args.mp3
        settings.mp3_only, settings.keep_flp_name = args.mp3_only, args.keep_names
        settings.name_tag, settings.full_auto, settings.skip_stems = args.tag, args.auto, args.no_stems
    plugins = discover_plugins(settings.vst_dirs)
    projects = pipeline.find_projects(args.paths)
    print(f"{len(projects)} project(s), {len(plugins)} plugins known")
    failures = reviews = 0
    for path in projects[:getattr(args, "limit", 0) or None]:
        print(f"\n=== {path.name}")
        try:
            a = pipeline.analyze(path, settings, plugins, {})
        except Exception as exc:  # keep going through the library
            print(f"  analysis failed: {type(exc).__name__}: {exc}")
            failures += 1
            continue
        print(f"  {a.project.tempo:g} BPM  {a.key.label} ({a.key.confidence:.0%})")
        for i in a.instruments:
            print(f"  [{'x' if i.include else ' '}] {i.channel_iid:3} {i.status.value:22} {i.label[:34]:34} {i.role}")
        for s in a.sections[:3]:
            print(f"  section bar {s.start_tick // a.project.ticks_per_bar + 1}: {s.score} {'; '.join(s.reasons)}")
        if args.command == "run":
            result = pipeline.process(a, settings, progress=lambda stage, f: print(f"  .. {stage}", flush=True))
            print(f"  -> {result.status.value}: {result.out_dir}")
            for m in result.messages:
                print(f"     {m}")
            failures += result.status == Status.FAILED
            reviews += result.status == Status.NEEDS_REVIEW
    return 1 if failures else 2 if reviews else 0  # 2: finished, but some packs need a listen


if __name__ == "__main__":
    raise SystemExit(main())
