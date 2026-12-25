"""Portable Windows filenames for exported packs."""
import re
import unicodedata
from .models import Instrument

_MAX_UNITS = 180
_RESERVED = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
    f"{prefix}{digit}" for prefix in ("COM", "LPT") for digit in "123456789¹²³"
}


def _bounded(text: str, limit: int) -> str:
    return text.encode("utf-16-le", errors="ignore")[:limit * 2].decode(
        "utf-16-le", errors="ignore"
    ).rstrip(" .")


def safe_filename(text: str) -> str:
    text = unicodedata.normalize("NFC", str(text))
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", text).strip(" .")
    if text.partition(".")[0].rstrip().upper() in _RESERVED:
        text = "_" + text
    return _bounded(text, _MAX_UNITS) or "Untitled"


def project_folder_name(template: str, **fields) -> str:
    values = dict.fromkeys(("name", "project", "bpm", "key", "producer", "tag", "date", "uid", "plugins"), "")
    values.update({key: value for key, value in fields.items() if value is not None})
    if isinstance(values["plugins"], (list, tuple)):
        values["plugins"] = ", ".join(values["plugins"])
    return safe_filename(template.format_map(values))


_WORDS = (
    "Midnight Halo Ember Vapor Mirage Static Eclipse Frost Onyx Phantom Cobalt Venom Ashfall Hollow Nocturne "
    "Glacier Solace Fever Orbit Relic Sable Tempest Lotus Wraith Comet Obsidian Dusk Aurora Cinder Mercury "
    "Paradox Silhouette Reverie Monsoon Quartz Harbor Tundra Zenith Riptide Oracle Seraph Lantern Vertigo "
    "Afterglow Nimbus Catacomb Meridian Sirocco Daydream Labyrinth Pulsar Mosaic Undertow Citadel Velour "
    "Bramble Cascade Ivory Thorn Nebula Requiem Saffron Driftwood Voltage Marrow Sanctum Horizon Echo"
).split()
_QUALIFIERS = (
    "Pale Silent Crimson Lunar Broken Golden Frozen Neon Distant Sunken Velvet Electric Ancient Restless "
    "Violet Wild Faded Iron Glass Northern Scarlet Quiet Burning Hidden Lost Silver Black Deep Cold Sacred"
).split()


def loop_name(seed: str, taken: set[str] = frozenset()) -> str:
    """A memorable name, stable for a given project hash, that no other project in the library uses."""
    used = {name.casefold() for name in taken}
    start = int(seed[:12] or "0", 16)
    pools = (_WORDS, [f"{q} {w}" for q in _QUALIFIERS for w in _WORDS])
    for pool in pools:
        for step in range(len(pool)):
            candidate = pool[(start + step) % len(pool)]
            if candidate.casefold() not in used:
                return candidate
    return f"Loop {seed[:8]}"


def clean_tag(tag: str) -> str:
    tag = tag.strip()
    return _bounded(safe_filename(tag), 40) if tag else ""


def with_tag(name: str, tag: str) -> str:
    """'Full Melody' -> 'Full Melody @yourname' (keeps any file extension outside the tag)."""
    tag = clean_tag(tag)
    if not tag or tag.casefold() in name.casefold():
        return name
    stem, dot, ext = name.rpartition(".")
    if dot and ext.lower() in ("wav", "flac", "mp3"):
        return f"{_bounded(stem, _MAX_UNITS - len(tag) - 6)} {tag}.{ext}"
    return f"{_bounded(name, _MAX_UNITS - len(tag) - 1)} {tag}"


def stem_filename(index: int, instrument: Instrument, ext: str) -> str:
    title = instrument.label.strip() or instrument.plugin
    plugin = instrument.plugin.strip()
    if plugin and title.casefold() != plugin.casefold() and not title.casefold().startswith(
        plugin.casefold() + " - "
    ):
        title = f"{plugin} - {title}"
    suffix = safe_filename(ext.strip(".")) if ext.strip(".") else ""
    if suffix:
        suffix = "." + _bounded(suffix, 12)
    suffix_units = len(suffix.encode("utf-16-le")) // 2
    return _bounded(safe_filename(f"{index:02d} - {title}"), _MAX_UNITS - suffix_units) + suffix
