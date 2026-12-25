"""Local catalog, analysis cache, and persistent queue."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from dataclasses import asdict, fields
from pathlib import Path
from threading import RLock

from .classify import playlist_material
from .models import Analysis, Melodic, PluginRecord, ProjectInfo, Settings, Status


def _path_key(path: str | Path) -> str:
    return os.path.normcase(str(Path(path).resolve()))


def melody_fingerprint(project: ProjectInfo, channel_iids: set[int]) -> str | None:
    played, _ = playlist_material(project)
    by_channel = [played[iid] for iid in channel_iids if played.get(iid)]
    tracks = []
    for notes in by_channel:
        if len(notes) < 3 or len({note.key for note in notes}) < 2:
            continue
        first = min(note.position for note in notes)
        tonic = min(note.key for note in notes)
        tracks.append(sorted(
            (round((note.position - first) * 96 / max(1, project.ppq)),
             round(note.length * 96 / max(1, project.ppq)), note.key - tonic)
            for note in notes
        ))
    if not tracks:
        return None
    return hashlib.sha256(json.dumps(sorted(tracks), separators=(",", ":")).encode()).hexdigest()


class Database:
    def __init__(self, path: str | Path):
        self._lock = RLock()
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False, timeout=10)
        self._db.row_factory = sqlite3.Row
        with self._db:
            self._db.execute("PRAGMA foreign_keys = ON")
            self._db.execute("PRAGMA journal_mode = WAL")
            self._db.execute("PRAGMA synchronous = NORMAL")  # safe with WAL; no disk flush on every row
            self._db.executescript("""
                CREATE TABLE IF NOT EXISTS values_store (
                    key TEXT PRIMARY KEY, value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS projects (
                    path TEXT PRIMARY KEY, sha256 TEXT NOT NULL, summary TEXT,
                    fingerprint TEXT, status TEXT NOT NULL DEFAULT 'pending',
                    messages TEXT NOT NULL DEFAULT '[]', out_dir TEXT
                );
                CREATE INDEX IF NOT EXISTS projects_sha ON projects(sha256);
                CREATE INDEX IF NOT EXISTS projects_fingerprint ON projects(fingerprint);
                CREATE TABLE IF NOT EXISTS overrides (
                    key TEXT PRIMARY KEY, value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS queue (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    path TEXT NOT NULL REFERENCES projects(path),
                    state TEXT NOT NULL DEFAULT 'queued',
                    payload TEXT NOT NULL DEFAULT '{}',
                    message TEXT NOT NULL DEFAULT ''
                );
                CREATE UNIQUE INDEX IF NOT EXISTS active_queue_path
                    ON queue(path) WHERE state IN ('queued', 'running');
            """)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def _load(self, key: str, default):
        with self._lock:
            row = self._db.execute("SELECT value FROM values_store WHERE key = ?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def _save(self, key: str, value) -> None:
        with self._lock, self._db:
            self._db.execute("INSERT OR REPLACE INTO values_store VALUES (?, ?)", (key, json.dumps(value)))

    def load_settings(self) -> Settings:
        data = self._load("settings", {})
        return Settings(**{field.name: data[field.name] for field in fields(Settings) if field.name in data})

    def save_settings(self, settings: Settings) -> None:
        self._save("settings", settings.to_dict())

    def upsert_project(self, path: str | Path, sha256: str) -> bool:
        """Return whether the path is new or its content hash changed."""
        with self._lock, self._db:
            result = self._db.execute("""
                INSERT INTO projects(path, sha256) VALUES (?, ?)
                ON CONFLICT(path) DO UPDATE SET sha256 = excluded.sha256, summary = NULL,
                    fingerprint = NULL, status = 'pending', messages = '[]', out_dir = NULL
                WHERE projects.sha256 <> excluded.sha256
            """, (_path_key(path), sha256))
            return result.rowcount == 1

    def save_analysis(self, analysis: Analysis, fingerprint: str | None = None) -> None:
        project = analysis.project
        summary = {
            "tempo": project.tempo, "numerator": project.numerator, "denominator": project.denominator,
            "key": asdict(analysis.key), "instruments": [asdict(item) for item in analysis.instruments],
            "sections": [asdict(item) for item in analysis.sections], "warnings": project.warnings,
        }
        with self._lock, self._db:
            self.upsert_project(project.path, project.sha256)
            self._db.execute("""
                UPDATE projects SET summary = ?, fingerprint = ?,
                    status = CASE WHEN status = 'pending' THEN 'analyzed' ELSE status END
                WHERE path = ? AND sha256 = ?
            """, (json.dumps(summary), fingerprint, _path_key(project.path), project.sha256))

    @staticmethod
    def _project_row(row: sqlite3.Row) -> dict:
        result = dict(row)
        result["summary"] = json.loads(result["summary"]) if result["summary"] else None
        result["messages"] = json.loads(result["messages"])
        return result

    def get_project(self, path: str | Path) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM projects WHERE path = ?", (_path_key(path),)).fetchone()
        return self._project_row(row) if row else None

    def list_projects(self) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM projects ORDER BY path").fetchall()
        return [self._project_row(row) for row in rows]

    def set_project_status(self, path, status: Status, messages=(), out_dir=None) -> None:
        with self._lock, self._db:
            self._db.execute("UPDATE projects SET status = ?, messages = ?, out_dir = ? WHERE path = ?",
                             (Status(status).value, json.dumps(list(messages)),
                              os.fspath(out_dir) if out_dir else None, _path_key(path)))

    def duplicates(self, sha256: str = "", fingerprint: str | None = None,
                   exclude_path: str | Path | None = None) -> list[dict]:
        exclude = _path_key(exclude_path) if exclude_path else None
        with self._lock:
            rows = self._db.execute("""
                SELECT * FROM projects WHERE (sha256 = ? AND ? <> '' OR fingerprint = ?)
                AND (? IS NULL OR path <> ?) ORDER BY path
            """, (sha256, sha256, fingerprint, exclude, exclude)).fetchall()
        return [self._project_row(row) for row in rows]

    def load_overrides(self) -> dict[str, str]:
        with self._lock:
            return dict(self._db.execute("SELECT key, value FROM overrides").fetchall())

    def set_override(self, key: str, value: Melodic | str | None) -> None:
        with self._lock, self._db:
            if value is None:
                self._db.execute("DELETE FROM overrides WHERE key = ?", (key,))
            else:
                self._db.execute("INSERT OR REPLACE INTO overrides VALUES (?, ?)", (key, Melodic(value).value))

    def load_plugins(self) -> list[PluginRecord]:
        return [PluginRecord(**entry) for entry in self._load("plugins", [])]

    def save_plugins(self, plugins: list[PluginRecord]) -> None:
        self._save("plugins", [asdict(plugin) for plugin in plugins])

    def enqueue(self, path: str | Path, payload: dict | None = None) -> int:
        key = _path_key(path)
        with self._lock, self._db:
            self._db.execute("INSERT OR IGNORE INTO projects(path, sha256) VALUES (?, '')", (key,))
            self._db.execute("INSERT OR IGNORE INTO queue(path, payload) VALUES (?, ?)",
                             (key, json.dumps(payload or {})))
            row = self._db.execute(
                "SELECT id FROM queue WHERE path = ? AND state IN ('queued', 'running')", (key,)
            ).fetchone()
        return row["id"]

    def enqueue_many(self, paths) -> None:
        keys = [_path_key(path) for path in paths]
        with self._lock, self._db:
            self._db.executemany("INSERT OR IGNORE INTO projects(path, sha256) VALUES (?, '')", [(k,) for k in keys])
            self._db.executemany("INSERT OR IGNORE INTO queue(path, payload) VALUES (?, '{}')", [(k,) for k in keys])

    def clear_queue(self) -> int:
        """Remove every queue entry except the one being processed. Projects and exports are untouched."""
        with self._lock, self._db:
            return self._db.execute("DELETE FROM queue WHERE state <> 'running'").rowcount

    def remove_projects(self, paths) -> int:
        """Forget projects (and their waiting or finished queue entries). No file on disk is touched."""
        keys = [(_path_key(path),) for path in paths]
        with self._lock, self._db:
            self._db.executemany("DELETE FROM queue WHERE path = ? AND state <> 'running'", keys)
            return self._db.executemany(
                "DELETE FROM projects WHERE path = ? AND path NOT IN (SELECT path FROM queue)", keys).rowcount

    @staticmethod
    def _queue_row(row: sqlite3.Row) -> dict:
        return {**dict(row), "payload": json.loads(row["payload"])}

    def list_queue(self) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM queue ORDER BY id").fetchall()
        return [self._queue_row(row) for row in rows]

    def next(self) -> dict | None:
        """Atomically claim the oldest queued project."""
        with self._lock, self._db:
            row = self._db.execute("""
                UPDATE queue SET state = 'running'
                WHERE id = (SELECT id FROM queue WHERE state = 'queued' ORDER BY id LIMIT 1)
                RETURNING *
            """).fetchone()
        return self._queue_row(row) if row else None

    def mark(self, job_id: int, state: str, message: str = "") -> None:
        if state not in {"queued", "running", "success", "failed", "cancelled", "needs_review"}:
            raise ValueError(f"Unknown queue state: {state}")
        with self._lock, self._db:
            self._db.execute("UPDATE queue SET state = ?, message = ? WHERE id = ?", (state, message, job_id))

    def finish_job(self, job_id: int, state: str, status: Status, messages: list[str], out_dir=None) -> None:
        if state not in {"success", "failed", "cancelled", "needs_review"}:
            raise ValueError(f"Unknown queue outcome: {state}")
        with self._lock, self._db:
            row = self._db.execute("""
                UPDATE queue SET state = ?, message = ? WHERE id = ? AND state = 'running' RETURNING path
            """, (state, "\n".join(messages) or state.replace("_", " ").title(), job_id)).fetchone()
            if row is not None:
                self._db.execute("UPDATE projects SET status = ?, messages = ?, out_dir = ? WHERE path = ?",
                                 (Status(status).value, json.dumps(messages),
                                  os.fspath(out_dir) if out_dir else None, row["path"]))

    def recover_interrupted(self) -> int:
        with self._lock, self._db:
            recovered = self._db.execute(
                "UPDATE queue SET state = 'queued', message = 'Recovered after interruption' WHERE state = 'running'"
            ).rowcount
            self._db.execute("""
                UPDATE projects SET status = CASE WHEN summary IS NULL THEN 'pending' ELSE 'analyzed' END
                WHERE status = 'processing'
            """)
            return recovered
