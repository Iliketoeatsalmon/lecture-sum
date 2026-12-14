from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from dataclasses import dataclass, fields
from datetime import datetime
from pathlib import Path

STATUSES = ("recording", "queued", "transcribing", "summarizing", "done", "error", "interrupted")

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, title TEXT NOT NULL, type TEXT NOT NULL, course TEXT,
    lang TEXT NOT NULL, status TEXT NOT NULL, progress REAL NOT NULL DEFAULT 0.0,
    error TEXT, audio_path TEXT, duration REAL NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL, language TEXT, segments TEXT, summary_md TEXT,
    note_path TEXT, transcript_note_path TEXT, mime TEXT
);
CREATE TABLE IF NOT EXISTS pins (job_id TEXT NOT NULL, t REAL NOT NULL, label TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS peaks (job_id TEXT PRIMARY KEY, data TEXT NOT NULL);
"""


@dataclass
class Job:
    id: str; title: str; type: str; course: str | None; lang: str; status: str
    progress: float; error: str | None; audio_path: str | None; duration: float
    created_at: str; language: str | None; segments: list | None; summary_md: str | None
    note_path: str | None; transcript_note_path: str | None; mime: str | None
    segment_count: int = 0
    course_id: str | None = None
    updated_at: str | None = None


_JOB_FIELDS = {f.name for f in fields(Job)} - {"segment_count"}
_LIST_COLS = ("id, title, type, course, lang, status, progress, error, audio_path, duration, created_at,"
              " language, NULL AS segments, summary_md, note_path, transcript_note_path, mime, course_id, updated_at,"
              " COALESCE(json_array_length(segments), 0) AS segment_count")


class DB:
    def __init__(self, path: Path):
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(SCHEMA)
        if "course_id" not in {r["name"] for r in self._conn.execute("PRAGMA table_info(jobs)")}:
            self._conn.execute("ALTER TABLE jobs ADD COLUMN course_id TEXT")
        if "updated_at" not in {r["name"] for r in self._conn.execute("PRAGMA table_info(jobs)")}:
            self._conn.execute("ALTER TABLE jobs ADD COLUMN updated_at TEXT")
            self._conn.execute("UPDATE jobs SET updated_at = created_at")
        self._conn.commit()

    @property
    def conn(self) -> sqlite3.Connection:
        return self._conn

    @property
    def lock(self) -> threading.Lock:
        return self._lock

    @staticmethod
    def _to_job(row: sqlite3.Row) -> Job:
        d = dict(row)
        d["segments"] = json.loads(d["segments"]) if d["segments"] is not None else None
        if "segment_count" not in d:
            d["segment_count"] = len(d["segments"] or [])
        return Job(**d)

    def _get(self, job_id: str) -> Job | None:
        row = self._conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return self._to_job(row) if row else None

    def create_job(self, *, title, type, course, lang, audio_path, status="queued", duration=0.0, mime=None,
                   course_id=None, job_id=None, created_at=None) -> Job:
        if status not in STATUSES:
            raise ValueError(f"bad status: {status}")
        job_id = job_id or uuid.uuid4().hex[:12]
        created = created_at or datetime.now().isoformat(timespec="microseconds")
        with self._lock:
            self._conn.execute(
                "INSERT INTO jobs (id, title, type, course, lang, status, audio_path, duration, mime, created_at, course_id, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (job_id, title, type, course, lang, status, audio_path, duration, mime, created, course_id, created),
            )
            self._conn.commit()
            return self._get(job_id)

    def get(self, job_id) -> Job | None:
        with self._lock:
            return self._get(job_id)

    def list_by_ids(self, ids) -> list[Job]:
        """Jobs without parsing segments (segment_count only), for feed pages."""
        ids = list(ids)
        if not ids:
            return []
        with self._lock:
            rows = self._conn.execute(
                f"SELECT {_LIST_COLS} FROM jobs WHERE id IN ({','.join('?' * len(ids))})", ids).fetchall()
        return [self._to_job(r) for r in rows]

    def list(self, *, type=None, course=None, course_id=None, limit=50) -> list[Job]:
        where, args = [], []
        if type is not None:
            where.append("type = ?"); args.append(type)
        if course is not None:
            where.append("course = ?"); args.append(course)
        if course_id is not None:
            where.append("course_id = ?"); args.append(course_id)
        sql = f"SELECT {_LIST_COLS} FROM jobs"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY created_at DESC, rowid DESC LIMIT ?"
        args.append(limit)
        with self._lock:
            return [self._to_job(r) for r in self._conn.execute(sql, args).fetchall()]

    def any_busy(self) -> bool:
        with self._lock:
            return self._conn.execute(
                "SELECT EXISTS(SELECT 1 FROM jobs WHERE status IN ('transcribing','summarizing','recording'))"
            ).fetchone()[0] == 1

    def any_recording(self) -> bool:
        with self._lock:
            return self._conn.execute(
                "SELECT EXISTS(SELECT 1 FROM jobs WHERE status = 'recording')").fetchone()[0] == 1

    def update(self, job_id, **fields_) -> Job:
        unknown = set(fields_) - (_JOB_FIELDS - {"id"})
        if unknown:
            raise ValueError(f"unknown fields: {sorted(unknown)}")
        if "status" in fields_ and fields_["status"] not in STATUSES:
            raise ValueError(f"bad status: {fields_['status']}")
        if fields_.get("segments") is not None:
            fields_["segments"] = json.dumps(fields_["segments"], ensure_ascii=False)
        fields_["updated_at"] = datetime.now().isoformat(timespec="microseconds")
        with self._lock:
            if fields_:
                assignments = ", ".join(f"{k} = ?" for k in fields_)
                self._conn.execute(f"UPDATE jobs SET {assignments} WHERE id = ?", (*fields_.values(), job_id))
                self._conn.commit()
            job = self._get(job_id)
            if job is None:
                raise KeyError(job_id)
            return job

    def delete(self, job_id) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            self._conn.execute("DELETE FROM pins WHERE job_id = ?", (job_id,))
            self._conn.execute("DELETE FROM peaks WHERE job_id = ?", (job_id,))
            self._conn.commit()

    def next_queued(self) -> Job | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM jobs WHERE status = 'queued' ORDER BY created_at ASC, rowid ASC LIMIT 1"
            ).fetchone()
            return self._to_job(row) if row else None

    @staticmethod
    def _now() -> str:
        return datetime.now().isoformat(timespec="microseconds")

    def recover(self) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE jobs SET status = 'queued', progress = 0, updated_at = ? WHERE status IN ('transcribing', 'summarizing')",
                (self._now(),))
            self._conn.execute("UPDATE jobs SET status = 'interrupted', updated_at = ? WHERE status = 'recording'", (self._now(),))
            self._conn.commit()

    def add_pin(self, job_id, t_seconds: float, label: str = "") -> None:
        with self._lock:
            self._conn.execute("INSERT INTO pins (job_id, t, label) VALUES (?, ?, ?)", (job_id, t_seconds, label))
            self._conn.commit()

    def pins(self, job_id) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT t, label FROM pins WHERE job_id = ? ORDER BY t ASC", (job_id,)
            ).fetchall()
            return [{"t": r["t"], "label": r["label"]} for r in rows]

    def set_peaks(self, job_id, peaks: list[float]) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO peaks (job_id, data) VALUES (?, ?)"
                " ON CONFLICT(job_id) DO UPDATE SET data = excluded.data",
                (job_id, json.dumps(peaks)),
            )
            self._conn.commit()

    def get_peaks(self, job_id) -> list[float] | None:
        with self._lock:
            row = self._conn.execute("SELECT data FROM peaks WHERE job_id = ?", (job_id,)).fetchone()
            return json.loads(row["data"]) if row else None
