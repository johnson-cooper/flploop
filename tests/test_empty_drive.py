import os

from flploop import sample
from flploop.sample import relocate, resolve


def test_sample_on_a_drive_without_a_disk_counts_as_missing(monkeypatch, tmp_path):
    real = os.stat

    def stat(path, *args, **kwargs):
        if str(path).lower().startswith("f:"):
            raise OSError(22, "The volume does not contain a recognized file system", str(path), 1005)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", stat)
    assert resolve(r"f:\kits\tag.wav", str(tmp_path / "beat.flp")) is None


def test_sample_is_found_after_its_drive_letter_changed(monkeypatch):
    monkeypatch.setattr(os, "listdrives", lambda: ["C:\\", "D:\\", "F:\\"])
    monkeypatch.setattr(os.path, "isfile", lambda path: str(path).lower() == r"d:\kits\brass.wav")
    monkeypatch.setattr(os.path, "isdir", lambda path: True)
    sample._drives.clear()
    assert relocate(r"F:\kits\brass.wav") == r"D:\kits\brass.wav"
    assert relocate(r"F:\kits\gone.wav") is None
    assert relocate(r"D:\kits\brass.wav") is None  # already where it says
