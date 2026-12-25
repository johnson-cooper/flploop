import json

from flploop.models import Channel
from flploop.plugins import discover_plugins, display_name, match_plugin


def _local_only(monkeypatch):
    from flploop import plugins
    monkeypatch.setattr(plugins, "_registry_paths", lambda: ([], []))
    for name in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("USERPROFILE", "invalid-local-profile-for-tests")


def test_fl_nfo_and_moduleinfo_are_merged_without_loading_binary(monkeypatch, tmp_path):
    _local_only(monkeypatch)
    plugins_dir = tmp_path / "VST3"
    bundle = plugins_dir / "Serum2.vst3"
    resources = bundle / "Contents" / "Resources"
    resources.mkdir(parents=True)
    binary = bundle / "Contents" / "x86_64-win" / "Serum2.vst3"
    binary.parent.mkdir()
    binary.write_bytes(b"This file is intentionally not a plugin")
    (resources / "moduleinfo.json").write_text(json.dumps({
        "Name": "Serum2", "Factory Info": {"Vendor": "Xfer Records"}, "Version": "2.1",
        "Classes": [
            {"CID": "AABC", "Category": "Audio Module Class", "Name": "Serum 2", "Sub Categories": ["Instrument"]},
            {"CID": "BABC", "Category": "Audio Module Class", "Name": "Serum 2 FX", "Sub Categories": ["Fx"]},
            {"CID": "CABC", "Category": "Component Controller Class", "Name": "Controller"},
        ],
    }))
    user = tmp_path / "Image-Line"
    root = user / "FL Studio" / "Presets" / "Plugin database" / "Installed" / "Generators"
    (root / "VST3").mkdir(parents=True)
    (root / "VST3" / "Serum 2.nfo").write_text(
        f"fileversion=2\nps_name=Serum 2\nps_file_filename_0={binary}\n"
        "ps_file_vendorname_0=Xfer Records\nps_file_guid_0={AA-BC}\n"
    )
    (root / "Fruity").mkdir()
    (root / "Fruity" / "FL Keys.fst").write_bytes(b"database favorite")
    records = discover_plugins([str(plugins_dir)], [str(user)])
    assert len(records) == 3
    channel = Channel(1, "Patch", "instrument", "Serum2", "Xfer Records",
                      str(binary), "Fruity Wrapper", 0, True)
    record = match_plugin(channel, records)
    assert record and (record.name, record.kind, record.available) == ("Serum 2", "instrument", True)
    assert record.version == "2.1" and record.source == "fl_database"
    assert any(record.format == "native" and record.name == "FL Keys" for record in records)
    channel.plugin_name = "TRITON_Extreme"
    assert display_name(channel) == "TRITON Extreme"


def test_filesystem_only_discovers_vst2_and_flat_vst3(monkeypatch, tmp_path):
    _local_only(monkeypatch)
    for filename in ("Synth.dll", "Other.vst3"):
        (tmp_path / filename).write_bytes(b"placeholder")
    results = discover_plugins([str(tmp_path)], [])
    assert {(item.name, item.format, item.kind) for item in results} == {
        ("Synth", "vst2", "unknown"), ("Other", "vst3", "unknown")
    }
