import contextlib

from flploop.render import fl


def test_a_crash_only_rerenders_what_was_unfinished(monkeypatch, tmp_path):
    for name in ("full", "stem_1", "stem_2"):
        (tmp_path / f"{name}.flp").write_bytes(b"")
    launches = []

    def fake(fl_exe, variant_dir, out_dir, *args, **kwargs):
        names = sorted(p.stem for p in variant_dir.glob("*.flp"))
        launches.append(names)
        first = len(launches) == 1
        done = names[:-1] if first else names
        return fl.RenderOutcome(outputs={n: out_dir / f"{n}.wav" for n in done},
                                crashes=int(first), failed=names[len(done):])

    monkeypatch.setattr(fl, "_render_folder", fake)
    monkeypatch.setattr(fl, "render_lock", contextlib.nullcontext)
    monkeypatch.setattr(fl.time, "sleep", lambda s: None)
    out = fl.render_folder(None, tmp_path, tmp_path)
    assert launches == [["full", "stem_1", "stem_2"], ["stem_2"]]
    assert set(out.outputs) == {"full", "stem_1", "stem_2"} and out.crashes == 1 and not out.failed
