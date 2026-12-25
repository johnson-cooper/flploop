"""Discover plugin metadata from local files without loading plugins."""
from __future__ import annotations

import json
import os
import re
import struct
from dataclasses import replace
from pathlib import Path, PureWindowsPath

from .models import Channel, PluginRecord


def _identity(text: str) -> str:
    return "".join(char for char in text.casefold() if char.isalnum())


def _display(text: str) -> str:
    text = re.sub(r"[_\s]+", " ", text).strip()
    return re.sub(r"(?<=[A-Za-z])(?=\d+$)", " ", text)


def display_name(channel: Channel) -> str:
    fallback = {"sampler": "Sampler", "audio_clip": "Audio Clip", "layer": "Layer"}
    internal = channel.internal_name or ""
    if _identity(internal) in {"fruitywrapper", "wrapper"}:
        internal = ""
    return _display(channel.plugin_name or internal or fallback.get(channel.kind, "") or
                    (PureWindowsPath(channel.plugin_path).stem if channel.plugin_path else "Unknown Plugin"))


def _registry_paths() -> tuple[list[str], list[str]]:
    try:
        import winreg
    except ImportError:
        return [], []

    def read(hive, name, value, view=0):
        try:
            with winreg.OpenKey(hive, name, 0, winreg.KEY_READ | view) as key:
                result, _ = winreg.QueryValueEx(key, value)
            return [os.path.expandvars(result)] if isinstance(result, str) and result else []
        except OSError:
            return []

    fl_dirs, vst_dirs = [], []
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            fl_dirs.extend(read(hive, r"Software\Image-Line\Shared\Paths", "Shared data", view))
            for value in ("VSTPluginsPath", "VSTPath"):
                vst_dirs.extend(read(hive, r"Software\VST", value, view))
    return fl_dirs, vst_dirs


def _walk(root: Path):
    for directory, dirs, files in os.walk(root):
        dirs.sort(key=str.casefold)
        files.sort(key=str.casefold)
        yield Path(directory), dirs, files


def _metadata(path: Path) -> dict[str, str]:
    try:
        data = path.read_bytes()
    except OSError:
        return {}
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        source = data.decode("utf-16", errors="replace")
    else:
        try:
            source = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            source = data.decode("cp1252", errors="replace")
    result = {}
    for line in source.splitlines():
        key, separator, value = line.partition("=")
        if separator:
            result[_identity(key)] = value.strip().strip('"')
    return result


def _preset_identity(path: Path) -> dict[str, str]:
    from .flp.events import FlpFormatError, read

    try:
        _, events = read(path)
    except (OSError, FlpFormatError):
        return {}
    internal = next((event.data for event in events if event.id == 201), b"")
    encoding = "utf-16-le" if b"\0" in internal[1:-1] else "cp1252"
    internal_name = internal.decode(encoding, errors="replace").rstrip("\0")
    if internal_name != "Fruity Wrapper":
        return {"native": "1", "name": internal_name} if internal_name else {}
    data = next((event.data for event in events if event.id == 213), b"")
    identity_fields = {54: "name", 55: "filename", 56: "vendor"}
    cursor = 4
    result = {}
    while cursor + 12 <= len(data):
        event_id, length = struct.unpack_from("<IQ", data, cursor)
        cursor += 12
        end = cursor + length
        if end > len(data):
            break
        if event_id in identity_fields:
            result[identity_fields[event_id]] = data[cursor:end].decode("utf-8", errors="replace").rstrip("\0")
        cursor = end
    return result


def _kind(category: str, fallback: str = "unknown") -> str:
    category = category.casefold()
    if any(word in category for word in ("instrument", "synth", "generator")):
        return "instrument"
    if any(word in category for word in ("effect", "fx")):
        return "effect"
    return fallback


def _database_records(root: Path, installs: list[Path]):
    for directory, _, files in _walk(root):
        folders = [folder.casefold() for folder in directory.relative_to(root).parts]
        folder_kind = _kind(" ".join(folders))
        if "clap" in folders:
            continue
        names = {Path(name).stem for name in files if Path(name).suffix.lower() in (".nfo", ".fst")}
        for name in sorted(names, key=str.casefold):
            metadata = _metadata(directory / f"{name}.nfo")
            if not folders:
                continue
            entry = _preset_identity(directory / f"{name}.fst") if not (
                metadata.get("psfilefilename0") or metadata.get("filename")
            ) else {}
            raw_name = metadata.get("psname") or metadata.get("name") or metadata.get("pluginname") or entry.get("name") or name
            raw_path = (metadata.get("psfilefilename0") or metadata.get("filename") or metadata.get("path") or
                        metadata.get("pluginpath") or metadata.get("file") or entry.get("filename"))
            plugin_path = os.path.expandvars(raw_path) if raw_path else None
            format_hint = _identity(metadata.get("format") or metadata.get("type") or "")
            suffix = PureWindowsPath(plugin_path or "").suffix.lower()
            vst_folder = any("vst" in folder for folder in folders)
            if ("native" in folders or "fruity" in folders or entry.get("native") == "1" or
                    metadata.get("native") == "1" or metadata.get("psfileplugclass0") == "3"):
                fmt = "native"
            elif suffix == ".vst3" or "vst3" in format_hint or "vst3" in folders:
                fmt = "vst3"
            elif suffix == ".dll" or "vst" in format_hint or vst_folder:
                fmt = "vst2"
            elif root.name == "Plugin database" and (
                name.casefold().startswith(("fruity ", "fl ")) or "data" in
                {part.casefold() for part in root.parts}
            ):
                fmt = "native"
            elif metadata or "installed" in folders:
                continue
            else:
                # A favorite preset alone does not prove an installed plugin.
                continue

            if plugin_path and plugin_path.lower().startswith("%flpath%"):
                relative = plugin_path[len("%FLPath%"):].lstrip("\\/")
                plugin_path = next((str(install / relative) for install in installs
                                    if (install / relative).is_file()), None)
            if plugin_path and not Path(plugin_path).is_absolute():
                relative = directory / plugin_path
                if relative.exists():
                    plugin_path = str(relative)
            category = metadata.get("psfilecategory0") or metadata.get("category") or metadata.get("subcategory")
            kind = _kind(category or "", folder_kind)
            if metadata.get("issynth") == "1":
                kind = "instrument"
            elif metadata.get("iseffect") == "1":
                kind = "effect"
            yield PluginRecord(
                _display(raw_name), plugin_path, fmt, kind,
                vendor=(metadata.get("psfilevendorname0") or metadata.get("vendor") or
                        metadata.get("manufacturer") or entry.get("vendor")),
                version=metadata.get("version"),
                uid=metadata.get("psfileguid0") or metadata.get("uid") or metadata.get("cid") or metadata.get("uniqueid"),
                category=category, aliases=list(dict.fromkeys(filter(None, (
                    name, raw_name, metadata.get("psfilename0"), entry.get("name"),
                )))),
                available=fmt == "native" or bool(plugin_path and os.path.exists(plugin_path)),
                source="fl_database",
            )


def _vst3_records(bundle: Path):
    metadata_paths = (bundle / "Contents" / "Resources" / "moduleinfo.json",
                      bundle / "Contents" / "moduleinfo.json", bundle / "moduleinfo.json")
    for path in metadata_paths:
        try:
            source = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if not isinstance(source, dict):
            continue
        classes = source.get("Classes") or []
        factory = source.get("Factory Info") or {}
        for item in classes:
            if not isinstance(item, dict) or item.get("Category") != "Audio Module Class":
                continue
            name = item.get("Name") or source.get("Name") or bundle.stem
            category = "|".join(item.get("Sub Categories") or [])
            yield PluginRecord(
                _display(name), str(bundle), "vst3", _kind(category),
                vendor=item.get("Vendor") or factory.get("Vendor"),
                version=item.get("Version") or source.get("Version"),
                uid=item.get("CID"), category=category or None,
                aliases=[name, bundle.stem] if sum(
                    isinstance(entry, dict) and entry.get("Category") == "Audio Module Class"
                    for entry in classes
                ) == 1 else [name],
                source="moduleinfo",
            )
        return


def _filesystem_records(root: Path):
    for directory, dirs, files in _walk(root):
        bundles = [name for name in dirs if name.lower().endswith(".vst3")]
        for name in bundles:
            dirs.remove(name)
        for name in bundles + files:
            path = directory / name
            suffix = path.suffix.lower()
            if suffix not in (".dll", ".vst3"):
                continue
            if suffix == ".vst3":
                records = list(_vst3_records(path))
                if records:
                    yield from records
                    continue
            yield PluginRecord(
                _display(path.stem), str(path), "vst3" if suffix == ".vst3" else "vst2",
                "unknown", aliases=[path.stem], source="filesystem",
            )


def _path_key(value: str | None) -> str:
    if not value:
        return ""
    path = PureWindowsPath(value)
    for index, part in enumerate(path.parts):
        if part.lower().endswith(".vst3"):
            return str(PureWindowsPath(*path.parts[:index + 1])).casefold()
    return str(path).casefold()


def _name_keys(record: PluginRecord) -> set[str]:
    return {_identity(name) for name in (record.name, *record.aliases) if name}


def _merge(records) -> list[PluginRecord]:
    merged: list[PluginRecord] = []
    for entry in records:
        entry_names = _name_keys(entry)
        for index, existing in enumerate(merged):
            if entry.format != existing.format or not entry_names & _name_keys(existing):
                continue
            if entry.uid and existing.uid and _identity(entry.uid) != _identity(existing.uid):
                continue
            if (entry.available and existing.available and entry.path and existing.path and
                    _path_key(entry.path) != _path_key(existing.path)):
                continue
            if entry.vendor and existing.vendor and _identity(entry.vendor) != _identity(existing.vendor):
                continue
            path = existing.path if existing.available and existing.path else entry.path or existing.path
            merged[index] = replace(
                existing, path=path, available=existing.available or entry.available,
                kind=entry.kind if existing.kind == "unknown" else existing.kind,
                aliases=list(dict.fromkeys(existing.aliases + entry.aliases + [entry.name])),
                vendor=existing.vendor or entry.vendor, uid=existing.uid or entry.uid,
                version=existing.version or entry.version, category=existing.category or entry.category,
            )
            break
        else:
            merged.append(entry)
    return merged


def discover_plugins(extra_dirs: list[str] = (), fl_user_dirs: list[str] | None = None) -> list[PluginRecord]:
    fl_registry, vst_registry = _registry_paths()
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    program_files = [Path(os.environ[key]) for key in ("ProgramFiles", "ProgramFiles(x86)") if os.environ.get(key)]
    user_roots = fl_user_dirs if fl_user_dirs is not None else [
        *(str(home / name / "Image-Line") for name in ("OneDrive/Documents", "Documents")), *fl_registry
    ]
    database_roots = []
    for raw_root in user_roots:
        root = Path(raw_root)
        database_roots.extend((
            root if root.name.casefold() == "plugin database" else root / "FL Studio/Presets/Plugin database",
            root / "Presets/Plugin database",
        ))
    installs = [install for program_root in program_files
                for install in sorted((program_root / "Image-Line").glob("FL Studio *"), reverse=True)]
    database_roots.extend(install / "Data/Patches/Plugin database" for install in installs)

    vst_roots = [Path(os.path.expandvars(directory)) for directory in (*extra_dirs, *vst_registry) if directory]
    vst_roots.append(Path(os.environ.get("LOCALAPPDATA") or home / "AppData/Local") / "Programs/Common/VST3")
    for root in program_files:
        vst_roots.extend(root / subdir for subdir in (
            "Common Files/VST3", "Common Files/VST2", "VstPlugins", "Steinberg/VstPlugins"
        ))

    database = [record for root in dict.fromkeys(database_roots) for record in _database_records(root, installs)]
    filesystem = [record for root in dict.fromkeys(vst_roots) for record in _filesystem_records(root)]
    filesystem.sort(key=lambda entry: entry.source != "moduleinfo")
    return sorted(_merge((*database, *filesystem)), key=lambda item: item.name.casefold())


def match_plugin(channel: Channel, plugins: list[PluginRecord]) -> PluginRecord | None:
    if channel.kind in ("sampler", "audio_clip", "automation", "layer") and not channel.plugin_name:
        return None
    name = _identity(display_name(channel))
    path = _path_key(channel.plugin_path)
    vendor = _identity(channel.plugin_vendor or "")
    candidates = []
    for record in plugins:
        if path and record.format != ("vst3" if path.endswith(".vst3") else "vst2"):
            continue
        name_match = name in _name_keys(record)
        path_match = bool(path and path == _path_key(record.path))
        if not name_match and not path_match:
            continue
        vendor_match = bool(vendor and vendor == _identity(record.vendor or ""))
        candidates.append(((name_match and path_match, path_match, vendor_match, record.available), record))
    return max(candidates, key=lambda item: item[0])[1] if candidates else None
