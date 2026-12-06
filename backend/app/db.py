from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from typing import Any, Iterable

from . import config

_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    source_path TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'created',
    duration REAL,
    width INTEGER,
    height INTEGER,
    fps REAL,
    has_audio INTEGER DEFAULT 1,
    language TEXT,
    error TEXT,
    settings_json TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS segments (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    idx INTEGER NOT NULL,
    start REAL NOT NULL,
    end REAL NOT NULL,
    score REAL DEFAULT 0,
    title TEXT DEFAULT '',
    reason TEXT DEFAULT '',
    selected INTEGER DEFAULT 1,
    face_x REAL DEFAULT 0.5,
    face_path TEXT,
    output_path TEXT,
    status TEXT DEFAULT 'pending',
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    project_id TEXT,
    type TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    progress REAL DEFAULT 0,
    stage TEXT DEFAULT '',
    message TEXT DEFAULT '',
    error TEXT,
    payload_json TEXT,
    result_json TEXT,
    cancel_requested INTEGER DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def now() -> float:
    return time.time()


@contextmanager
def get_db():
    config.ensure_dirs()
    conn = sqlite3.connect(str(config.DB_PATH), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        with _lock:
            yield conn
            conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    config.ensure_dirs()
    with get_db() as conn:
        conn.executescript(SCHEMA)
        for key, value in config.DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (key, value)
            )


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def create_project(
    name: str, source_path: str, duration: float | None, width: int | None,
    height: int | None, fps: float | None, has_audio: bool,
    project_id: str | None = None,
) -> dict[str, Any]:
    project_id = project_id or uuid.uuid4().hex[:12]
    ts = now()
    with get_db() as conn:
        conn.execute(
            """INSERT INTO projects
            (id, name, source_path, status, duration, width, height, fps, has_audio,
             settings_json, created_at, updated_at)
            VALUES (?, ?, ?, 'created', ?, ?, ?, ?, ?, '{}', ?, ?)""",
            (project_id, name, source_path, duration, width, height, fps,
             int(has_audio), ts, ts),
        )
    return get_project(project_id)  # type: ignore[return-value]


def get_project(project_id: str) -> dict[str, Any] | None:
    with get_db() as conn:
        row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    return row_to_dict(row)


def list_projects() -> list[dict[str, Any]]:
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM projects ORDER BY created_at DESC"
        ).fetchall()
    return [dict(r) for r in rows]


def update_project(project_id: str, **fields: Any) -> None:
    if not fields:
        return
    fields["updated_at"] = now()
    keys = ", ".join(f"{k} = ?" for k in fields)
    values = list(fields.values()) + [project_id]
    with get_db() as conn:
        conn.execute(f"UPDATE projects SET {keys} WHERE id = ?", values)


def delete_project(project_id: str) -> None:
    with get_db() as conn:
        conn.execute("DELETE FROM segments WHERE project_id = ?", (project_id,))
        conn.execute("DELETE FROM jobs WHERE project_id = ?", (project_id,))
        conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))


def replace_segments(project_id: str, segments: Iterable[dict[str, Any]]) -> None:
    with get_db() as conn:
        conn.execute("DELETE FROM segments WHERE project_id = ?", (project_id,))
        for idx, seg in enumerate(segments):
            conn.execute(
                """INSERT INTO segments
                (id, project_id, idx, start, end, score, title, reason, selected,
                 face_x, output_path, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    seg.get("id") or uuid.uuid4().hex[:12],
                    project_id,
                    idx,
                    float(seg["start"]),
                    float(seg["end"]),
                    float(seg.get("score", 0)),
                    seg.get("title", ""),
                    seg.get("reason", ""),
                    int(seg.get("selected", 1)),
                    float(seg.get("face_x", 0.5)),
                    seg.get("output_path"),
                    seg.get("status", "pending"),
                ),
            )


def list_segments(project_id: str) -> list[dict[str, Any]]:
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM segments WHERE project_id = ? ORDER BY idx", (project_id,)
        ).fetchall()
    return [dict(r) for r in rows]


def get_segment(segment_id: str) -> dict[str, Any] | None:
    with get_db() as conn:
        row = conn.execute("SELECT * FROM segments WHERE id = ?", (segment_id,)).fetchone()
    return row_to_dict(row)


def update_segment(segment_id: str, **fields: Any) -> None:
    if not fields:
        return
    keys = ", ".join(f"{k} = ?" for k in fields)
    values = list(fields.values()) + [segment_id]
    with get_db() as conn:
        conn.execute(f"UPDATE segments SET {keys} WHERE id = ?", values)


def create_job(job_type: str, project_id: str | None, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    job_id = uuid.uuid4().hex[:12]
    ts = now()
    with get_db() as conn:
        conn.execute(
            """INSERT INTO jobs
            (id, project_id, type, status, progress, stage, message, payload_json,
             created_at, updated_at)
            VALUES (?, ?, ?, 'queued', 0, '', '', ?, ?, ?)""",
            (job_id, project_id, job_type, json.dumps(payload or {}, ensure_ascii=False), ts, ts),
        )
    return get_job(job_id)  # type: ignore[return-value]


def get_job(job_id: str) -> dict[str, Any] | None:
    with get_db() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return row_to_dict(row)


def get_latest_job(project_id: str) -> dict[str, Any] | None:
    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM jobs WHERE project_id = ? ORDER BY created_at DESC LIMIT 1",
            (project_id,),
        ).fetchone()
    return row_to_dict(row)


def list_active_jobs() -> list[dict[str, Any]]:
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM jobs WHERE status IN ('queued', 'running') ORDER BY created_at"
        ).fetchall()
    return [dict(r) for r in rows]


def update_job(job_id: str, **fields: Any) -> None:
    if not fields:
        return
    fields["updated_at"] = now()
    keys = ", ".join(f"{k} = ?" for k in fields)
    values = list(fields.values()) + [job_id]
    with get_db() as conn:
        conn.execute(f"UPDATE jobs SET {keys} WHERE id = ?", values)


def request_cancel(job_id: str) -> None:
    update_job(job_id, cancel_requested=1, message="Запрошена остановка…")


def is_cancel_requested(job_id: str) -> bool:
    with get_db() as conn:
        row = conn.execute(
            "SELECT cancel_requested FROM jobs WHERE id = ?", (job_id,)
        ).fetchone()
    return bool(row and row["cancel_requested"])


def get_settings() -> dict[str, str]:
    with get_db() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
    return {r["key"]: r["value"] for r in rows}


def set_setting(key: str, value: str) -> None:
    with get_db() as conn:
        conn.execute(
            "INSERT INTO settings(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


def recover_stale_jobs() -> None:
    with get_db() as conn:
        conn.execute(
            "UPDATE jobs SET status = 'interrupted', message = 'Прервано при закрытии приложения', "
            "updated_at = ? WHERE status IN ('queued', 'running')",
            (now(),),
        )
        conn.execute("UPDATE projects SET status = 'paused' WHERE status = 'processing'")


def add_segment(project_id: str, start: float, end: float, title: str) -> dict[str, Any]:
    segment_id = uuid.uuid4().hex[:12]
    with get_db() as conn:
        idx = conn.execute("SELECT COALESCE(MAX(idx), -1) + 1 FROM segments WHERE project_id = ?",
                           (project_id,)).fetchone()[0]
        conn.execute("INSERT INTO segments (id, project_id, idx, start, end, title) VALUES (?, ?, ?, ?, ?, ?)",
                     (segment_id, project_id, idx, start, end, title))
    return get_segment(segment_id)
