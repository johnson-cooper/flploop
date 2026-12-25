from concurrent.futures import ThreadPoolExecutor

from flploop.db import Database
from flploop.models import Analysis, KeyEstimate, Melodic, PluginRecord, ProjectInfo, Settings, Status


def test_catalog_retains_analysis_until_hash_changes(tmp_path):
    db = Database(tmp_path / "data" / "cache.sqlite")
    path = tmp_path / "beat.flp"
    duplicate = tmp_path / "copy.flp"
    settings = Settings(output_dir=str(tmp_path))
    db.save_settings(settings)
    db.set_override("example", Melodic.PROBABLE_MELODY)
    db.save_plugins([PluginRecord("Synth", None, "native", "instrument")])
    assert db.upsert_project(path, "hash")
    project = ProjectInfo(str(path), "hash", "26", 150, 96, 4, 4, [], {}, {}, [], 0)
    db.save_analysis(Analysis(project, [], KeyEstimate("B", "minor", 1.0), []), "fingerprint")
    db.upsert_project(duplicate, "hash")
    assert not db.upsert_project(path, "hash")
    assert db.get_project(path)["summary"]["key"]["tonic"] == "B"
    assert len(db.duplicates("hash", exclude_path=path)) == 1
    assert len(db.duplicates(fingerprint="fingerprint", exclude_path=duplicate)) == 1
    db.set_project_status(path, Status.SUCCESS, ["done"], tmp_path)
    db.close()
    db = Database(tmp_path / "data" / "cache.sqlite")
    assert db.load_settings() == settings
    assert db.load_overrides() == {"example": "probable_melody"}
    assert db.load_plugins()[0].kind == "instrument"
    assert db.get_project(path)["status"] == "success"
    assert db.upsert_project(path, "changed")
    assert db.get_project(path)["summary"] is None
    db.close()


def test_queue_claims_are_atomic_and_recover_running_entries(tmp_path):
    db = Database(tmp_path / "cache.sqlite")
    project = tmp_path / "beat.flp"
    job_id = db.enqueue(project, {"start_bar": 9})
    assert db.enqueue(project) == job_id
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = list(pool.map(lambda _: db.next(), range(4)))
    assert sum(job is not None for job in jobs) == 1
    db.set_project_status(project, Status.PROCESSING)
    assert db.recover_interrupted() == 1
    assert db.next()["payload"] == {"start_bar": 9}
    db.mark(job_id, "failed", "Example error")
    assert db.get_project(project)["status"] == "pending"
    assert db.enqueue(project) > job_id
    assert db.list_queue()[0]["message"] == "Example error"
    db.close()


def test_queue_many_and_clear_keeps_the_running_job(tmp_path):
    database = Database(tmp_path / "q.sqlite3")
    database.enqueue_many([tmp_path / f"{i}.flp" for i in range(3)])
    running = database.next()
    assert database.clear_queue() == 2
    assert [job["id"] for job in database.list_queue()] == [running["id"]]
    database.close()
