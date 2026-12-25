import os

import pytest

from flploop.flp.project import load_project
from flploop.flp.variant import build_variant
from flploop.models import Section
from flploop.render import fl


def test_second_renderer_is_locked_out(monkeypatch, tmp_path):
    monkeypatch.setattr(fl, "app_data", lambda: tmp_path)
    with fl.render_lock():
        with pytest.raises(fl.RenderError):
            with fl.render_lock():
                pass
    with fl.render_lock():
        pass


def test_variant_never_writes_through_an_existing_file(tmp_path):
    fixtures = os.environ.get("FLPLOOP_FIXTURES")
    if not fixtures:
        pytest.skip("set FLPLOOP_FIXTURES to a folder of FLPs")
    from pathlib import Path
    source = tmp_path / "source.flp"
    source.write_bytes(sorted(Path(fixtures).glob("*.flp"))[-1].read_bytes())
    link = tmp_path / "link.flp"
    os.link(source, link)
    info = load_project(source)
    before = source.read_bytes()
    melody = {c.iid for c in info.channels if c.kind == "instrument" and c.enabled}
    with pytest.raises(FileExistsError):
        build_variant(source, link, info, Section(info.main_arrangement, 0, 8, 1.0), melody)
    assert source.read_bytes() == before
