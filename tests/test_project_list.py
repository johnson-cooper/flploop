from flploop.db import Database
from flploop.ui.app import stale_projects


def test_refresh_drops_moved_and_outside_projects_but_keeps_unreachable_ones(tmp_path):
    source, other, unplugged = tmp_path / "beats", tmp_path / "other", tmp_path / "unplugged"
    for folder in (source, other):
        folder.mkdir()
        (folder / "here.flp").write_bytes(b"x")
    paths = [str(source / "here.flp"), str(source / "moved.flp"), str(other / "here.flp"),
             str(unplugged / "beat.flp")]
    assert stale_projects(paths, [str(source), str(unplugged)]) == paths[1:3]
    assert stale_projects(paths[:3], []) == [paths[1]]


def test_removing_projects_keeps_the_one_being_rendered(tmp_path):
    database = Database(tmp_path / "db.sqlite3")
    paths = [tmp_path / f"{i}.flp" for i in range(3)]
    database.enqueue_many(paths)
    database.next()
    assert database.remove_projects(paths) == 2
    assert len(database.list_projects()) == len(database.list_queue()) == 1
    database.close()
