"""Drive the installed FL Studio's command-line renderer.

    FL64.exe /R /Ewav /F"<folder of variant FLPs>" /O"<output folder>"

Command-line renders use whatever the export dialog last saved, so the WAV bit depth is set to 32-bit float for
the duration of a render (we convert afterwards) and the user's value is restored, including after a crash.
"""
from __future__ import annotations

import contextlib
import ctypes
import json
import msvcrt
import os
import subprocess
import threading
import time
import winreg
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

IMAGE_LINE_KEY = r"SOFTWARE\Image-Line"
RENDER_FORM = IMAGE_LINE_KEY + r"\FL Studio {major}\General\WAVRenderForm"
AUDIO_OUTPUT = IMAGE_LINE_KEY + r"\FL Studio {major}\Devices\Audio output"
FORCED = {"WFBox": "2", "DitherBox": "0"}  # WFBox: 0 = 16 bit, 1 = 24 bit, 2 = 32 bit float
MISSING_DIALOG = "TMissingPluginsForm"
CRASH_DIALOG = ("TMsgForm", "Error")  # "FL Studio has encountered an error and needs to restart"
ATTEMPTS = 3
WM_CLOSE = 0x0010


class RenderError(RuntimeError):
    pass


class Cancelled(RenderError):
    pass


@dataclass
class RenderOutcome:
    outputs: dict[str, Path] = field(default_factory=dict)  # variant stem -> wav
    missing_plugin_dialogs: list[str] = field(default_factory=list)  # variant stems that raised it
    screenshots: list[Path] = field(default_factory=list)
    exit_code: int | None = None
    crashes: int = 0
    failed: list[str] = field(default_factory=list)  # variants that never rendered


def app_data() -> Path:
    path = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "FLPloop"
    path.mkdir(parents=True, exist_ok=True)
    return path


# ---------------------------------------------------------------- installation discovery
def find_installations(extra: str = "") -> list[Path]:
    """FL64.exe candidates, newest first."""
    found: list[Path] = []
    if extra:
        p = Path(extra)
        found.append(p / "FL64.exe" if p.is_dir() else p)
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, IMAGE_LINE_KEY + r"\Shared\Paths") as key:
                found.append(Path(winreg.QueryValueEx(key, "FL Studio")[0]))
        except OSError:
            pass
    for env in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
        base = os.environ.get(env)
        if base:
            found += sorted(Path(base).glob("Image-Line/FL Studio*/FL64.exe"), reverse=True)
    return list(dict.fromkeys(p for p in found if p.is_file()))


def major_version(fl_exe: Path) -> int:
    """'FL Studio 2026' -> 26, as used in FL's registry key and project versions."""
    digits = "".join(c for c in fl_exe.parent.name if c.isdigit())
    if not digits:
        raise RenderError(f"cannot tell the FL Studio version from {fl_exe.parent.name!r}")
    return int(digits[-2:])


def pick_installation(project_version: str, override: str = "") -> Path:
    installs = find_installations(override)
    if not installs:
        raise RenderError("FL Studio was not found; set its path in Settings")
    if override:
        return installs[0]
    needed = int(project_version.split(".")[0] or 0)
    usable = [p for p in installs if major_version(p) >= needed]
    if not usable:
        raise RenderError(f"project needs FL Studio {needed} or newer")
    return usable[0]


def is_fl_running() -> bool:
    out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True, errors="replace",
                         creationflags=subprocess.CREATE_NO_WINDOW)
    names = (line.split('","')[0].strip('"').lower() for line in out.stdout.splitlines())
    return any(n == "fl.exe" or n.startswith("fl64") for n in names)  # includes "FL64 (scaled).exe"


@contextlib.contextmanager
def render_lock():
    """One renderer per user across processes: FL and its registry settings are shared state."""
    with open(app_data() / "render.lock", "a+b") as fh:
        fh.seek(0)
        try:
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise RenderError("another FLPloop render is already running") from None
        try:
            yield
        finally:
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)


# ---------------------------------------------------------------- export settings guard
def restore_export_settings() -> None:
    """Undo a forced setting left behind by a crash. Safe to call at any time FL is not rendering."""
    backup = app_data() / "fl_settings_backup.json"
    if not backup.exists():
        return
    for entry in json.loads(backup.read_text(encoding="utf-8")):
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, entry["key"]) as key:
            for name, value in entry["values"].items():
                if value is None:
                    try:
                        winreg.DeleteValue(key, name)
                    except OSError:
                        pass
                else:
                    winreg.SetValueEx(key, name, 0, value[1], value[0])
    backup.unlink()


def _force_export_settings(major: int, sample_rate: int) -> None:
    restore_export_settings()
    wanted = {RENDER_FORM.format(major=major): FORCED,
              AUDIO_OUTPUT.format(major=major): {"Sample rate": str(sample_rate)}}
    saved = []
    for path, values in wanted.items():
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, path) as key:
            old: dict[str, list | None] = {}
            for name in values:
                try:
                    old[name] = list(winreg.QueryValueEx(key, name))
                except OSError:
                    old[name] = None
        saved.append({"key": path, "values": old})
    # the backup is on disk before anything changes, so a crash at any point can be undone
    (app_data() / "fl_settings_backup.json").write_text(json.dumps(saved), encoding="utf-8")
    for path, values in wanted.items():
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, path) as key:
            for name, value in values.items():
                winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)


# ---------------------------------------------------------------- window watching
def _windows(pid: int) -> list[tuple[int, str, str]]:
    user32 = ctypes.windll.user32
    found: list[tuple[int, str, str]] = []
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            cls, title = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cls, 256)
            user32.GetWindowTextW(hwnd, title, 256)
            found.append((hwnd, cls.value, title.value))
        return True

    user32.EnumWindows(proc(cb), 0)
    return found


def _capture(hwnd: int, out: Path) -> Path | None:
    """Screenshot one FL window (never the desktop) for the error report.

    PrintWindow asks the target to paint, so a hung FL would hang us: do it on a thread we can abandon.
    """
    done: list[Path] = []

    def work() -> None:
        try:
            from .wincapture import grab
            grab(hwnd, out)
            done.append(out)
        except Exception:  # diagnostics only
            pass

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    thread.join(5)
    return done[0] if done else None


# ---------------------------------------------------------------- rendering
def _render_folder(fl_exe: Path, variant_dir: Path, out_dir: Path, per_project_timeout: int,
                  cancelled: Callable[[], bool] = lambda: False,
                  progress: Callable[[int, int], None] = lambda done, total: None,
                  diagnostics_dir: Path | None = None, *, max_seconds: float,
                  sample_rate: int = 44100, min_seconds: float = 0.0) -> RenderOutcome:
    """Render every .flp in variant_dir with one FL launch.

    max_seconds is the longest legitimate output. FL is killed if any file grows past it (a runaway render
    otherwise looks like steady progress and can fill the disk).
    """
    variants = sorted(variant_dir.glob("*.flp"))
    if not variants:
        raise RenderError("nothing to render")
    if is_fl_running():
        raise RenderError("FL Studio is already open; close it so rendering cannot disturb your session")
    out_dir.mkdir(parents=True, exist_ok=True)
    outcome = RenderOutcome()
    diagnostics_dir = diagnostics_dir or out_dir

    max_bytes = int(max_seconds * sample_rate * 8) + (1 << 20)  # 32-bit float stereo
    deadline = time.monotonic() + per_project_timeout * len(variants)

    command = f'"{fl_exe}" /R /Ewav /F"{variant_dir.resolve()}" /O"{out_dir.resolve()}"'
    proc = None
    try:
        _force_export_settings(major_version(fl_exe), sample_rate)
        proc = subprocess.Popen(command)
        last_change, last_state, handled = time.monotonic(), None, set()
        while proc.poll() is None:
            time.sleep(0.5)
            if cancelled():
                raise Cancelled("render cancelled")
            files = sorted(out_dir.glob("*.wav"))
            state = tuple((f.name, f.stat().st_size) for f in files)
            for name, size in state:
                if size > max_bytes:
                    raise RenderError(f"runaway render: {name} is longer than {max_seconds:.0f}s; FL was stopped")
            if time.monotonic() > deadline:
                raise RenderError("rendering exceeded its overall time limit")
            if state != last_state:
                last_state, last_change = state, time.monotonic()
                progress(max(len(files) - 1, 0), len(variants))
            windows = _windows(proc.pid)
            for hwnd, cls, _title in windows:
                if (cls, _title) == CRASH_DIALOG:
                    outcome.crashes += 1
                    shot = _capture(hwnd, diagnostics_dir / f"crash_{len(outcome.screenshots)}.png")
                    if shot:
                        outcome.screenshots.append(shot)
                    proc.kill()
                    break
                if cls == MISSING_DIALOG and hwnd not in handled:
                    handled.add(hwnd)
                    done = {f.stem for f in files}
                    current = next((v.stem for v in variants if v.stem not in done), variants[-1].stem)
                    outcome.missing_plugin_dialogs.append(current)
                    shot = _capture(hwnd, diagnostics_dir / f"dialog_{len(outcome.screenshots)}.png")
                    if shot:
                        outcome.screenshots.append(shot)
                    ctypes.windll.user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
                    last_change = time.monotonic()
            if time.monotonic() - last_change > per_project_timeout:
                seen = ", ".join(f"{cls} {title!r}" for _, cls, title in windows)
                for i, (hwnd, _, _) in enumerate(windows[:4]):
                    _capture(hwnd, diagnostics_dir / f"stalled_{i}.png")
                raise RenderError(f"FL Studio stalled for {per_project_timeout}s (windows: {seen})")
        outcome.exit_code = proc.returncode
    finally:
        try:
            if proc is not None and proc.poll() is None:
                proc.kill()
                proc.wait(30)
        finally:
            restore_export_settings()

    # a file cut off by a crash is shorter than the section played twice
    min_bytes = max(int(min_seconds * sample_rate * 8), 1024)
    for v in variants:
        wav = out_dir / f"{v.stem}.wav"
        if wav.is_file() and wav.stat().st_size > min_bytes:
            outcome.outputs[v.stem] = wav
        else:
            wav.unlink(missing_ok=True)
            outcome.failed.append(v.stem)
    return outcome


def render_folder(fl_exe: Path, variant_dir: Path, *args, **kwargs) -> RenderOutcome:
    """Render a folder of variants, relaunching FL for whatever a crash left unfinished.

    Holds the cross-process lock for check, settings change, render and restore. Outcome.failed lists
    variants that still did not render after ATTEMPTS launches.
    """
    total = RenderOutcome()
    with render_lock():
        for _ in range(ATTEMPTS):
            outcome = _render_folder(fl_exe, variant_dir, *args, **kwargs)
            total.outputs.update(outcome.outputs)
            total.missing_plugin_dialogs += outcome.missing_plugin_dialogs
            total.screenshots += outcome.screenshots
            total.crashes += outcome.crashes
            total.exit_code, total.failed = outcome.exit_code, outcome.failed
            if not total.failed:
                break
            for name in outcome.outputs:  # temporary copies: finished ones need not render again
                (variant_dir / f"{name}.flp").unlink(missing_ok=True)
            time.sleep(3)  # let the dead process release its memory
    return total
