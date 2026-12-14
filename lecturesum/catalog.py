from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass, fields
from datetime import datetime

from .db import DB

PACK_STATUSES = ("none", "queued", "working", "done", "error")
PRESET_COLORS = ["#3b82f6", "#8b5cf6", "#30d158", "#ff9f0a", "#ff375f", "#64d2ff", "#bf5af2", "#ffd60a"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS courses (
    id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, color TEXT NOT NULL,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL, archived INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY, course_id TEXT NOT NULL, title TEXT NOT NULL, filename TEXT NOT NULL,
    path TEXT NOT NULL, pages INTEGER NOT NULL DEFAULT 0, size INTEGER NOT NULL DEFAULT 0,
    sha256 TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
    pack_status TEXT NOT NULL DEFAULT 'none', pack_md TEXT, pack_error TEXT,
    pack_model TEXT, pack_updated_at TEXT, note_path TEXT
);
CREATE INDEX IF NOT EXISTS idx_documents_course ON documents(course_id);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


@dataclass
class Course:
    id: str; name: str; color: str; created_at: str; updated_at: str; archived: bool


@dataclass
class Document:
    id: str; course_id: str; title: str; filename: str; path: str; pages: int; size: int; sha256: str
    created_at: str; updated_at: str; pack_status: str; pack_md: str | None; pack_error: str | None
    pack_model: str | None; pack_updated_at: str | None; note_path: str | None


_DOC_FIELDS = {f.name for f in fields(Document)} - {"id", "course_id", "created_at"}
_DOC_LIST_COLS = ", ".join(f.name if f.name != "pack_md" else "NULL AS pack_md" for f in fields(Document))


def norm_name(name) -> str:
    n = " ".join(str(name or "").split())
    if not n:
        raise ValueError("empty")
    return n


def _now() -> str:
    return datetime.now().isoformat(timespec="microseconds")


def _course(row) -> Course:
    d = dict(row)
    d["archived"] = bool(d["archived"])
    return Course(**d)


class Catalog:
    def __init__(self, db: DB):
        self._db = db
        self._conn = db.conn
        self._lock = db.lock
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    # ---- courses ----
    def _next_color(self) -> str:
        n = self._conn.execute("SELECT COUNT(*) FROM courses").fetchone()[0]
        return PRESET_COLORS[n % len(PRESET_COLORS)]

    def _dup(self, name: str, exclude=None) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM courses WHERE LOWER(name) = LOWER(?) AND id IS NOT ?", (name, exclude)).fetchone()
        return row is not None

    def _by_name(self, name):
        return self._conn.execute(
            "SELECT * FROM courses WHERE LOWER(name) = LOWER(?)", (norm_name(name),)).fetchone()

    def _insert_course(self, name: str, color: str | None, course_id: str | None = None) -> str:
        name = norm_name(name)
        if self._dup(name):
            raise ValueError("duplicate")
        cid, now = course_id or uuid.uuid4().hex[:12], _now()
        try:
            self._conn.execute(
                "INSERT INTO courses (id, name, color, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (cid, name, color or self._next_color(), now, now))
        except sqlite3.IntegrityError:
            raise ValueError("duplicate") from None
        return cid

    def _get_course(self, course_id) -> Course | None:
        row = self._conn.execute("SELECT * FROM courses WHERE id = ?", (course_id,)).fetchone()
        return _course(row) if row else None

    def migrate(self, settings_courses: list[dict]) -> None:
        """One-time seed of courses from settings/legacy jobs; later launches are no-ops."""
        with self._lock:
            if self._conn.execute("SELECT 1 FROM meta WHERE key = 'courses_migrated'").fetchone():
                return
            try:
                if not self._conn.execute("SELECT 1 FROM courses LIMIT 1").fetchone():
                    self._seed(settings_courses)
                self._conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('courses_migrated', '1')")
                self._conn.commit()
            except BaseException:
                self._conn.rollback()
                raise

    def _seed(self, settings_courses: list[dict]) -> None:
        names = [(c["name"], c.get("color")) for c in settings_courses if str(c.get("name") or "").strip()]
        names += [(r[0], None) for r in self._conn.execute(
            "SELECT DISTINCT course FROM jobs WHERE course IS NOT NULL AND TRIM(course) != '' ORDER BY course")]
        for name, color in names:
            if not self._by_name(name):
                self._insert_course(name, color)
        for jid, cname in self._conn.execute(
                "SELECT id, course FROM jobs WHERE course_id IS NULL AND course IS NOT NULL").fetchall():
            if str(cname).strip():
                row = self._by_name(cname)
                self._conn.execute("UPDATE jobs SET course_id = ?, course = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%f','now','localtime') WHERE id = ?",
                                   (row["id"], row["name"], jid))

    def courses(self, include_archived=False) -> list[Course]:
        sql = "SELECT * FROM courses" + ("" if include_archived else " WHERE archived = 0") + " ORDER BY name"
        with self._lock:
            return [_course(r) for r in self._conn.execute(sql)]

    def course(self, course_id) -> Course | None:
        with self._lock:
            return self._get_course(course_id)

    def course_by_name(self, name) -> Course | None:
        with self._lock:
            row = self._by_name(name)
            return _course(row) if row else None

    def ensure_course(self, name) -> Course:
        with self._lock:
            row = self._by_name(name)
            if row:
                if row["archived"]:
                    self._conn.execute("UPDATE courses SET archived = 0, updated_at = ? WHERE id = ?", (_now(), row["id"]))
                    self._conn.commit()
                    return self._get_course(row["id"])
                return _course(row)
            cid = self._insert_course(name, None)
            self._conn.commit()
            return self._get_course(cid)

    def create_course(self, name, color=None, course_id=None) -> Course:
        with self._lock:
            cid = self._insert_course(name, color, course_id)
            self._conn.commit()
            return self._get_course(cid)

    def update_course(self, course_id, *, name=None, color=None, archived=None) -> Course:
        with self._lock:
            if self._get_course(course_id) is None:
                raise KeyError(course_id)
            old = self._get_course(course_id).name
            if name is not None:
                name = norm_name(name)
                if self._dup(name, exclude=course_id):
                    raise ValueError("duplicate")
            try:
                if name is not None:
                    self._conn.execute("UPDATE courses SET name = ? WHERE id = ?", (name, course_id))
                    self._conn.execute(
                        "UPDATE jobs SET course = ?, course_id = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%f','now','localtime') WHERE course_id = ?"
                        " OR (course_id IS NULL AND course = ?)", (name, course_id, course_id, old))
                if color is not None:
                    self._conn.execute("UPDATE courses SET color = ? WHERE id = ?", (color, course_id))
                if archived is not None:
                    self._conn.execute("UPDATE courses SET archived = ? WHERE id = ?", (int(bool(archived)), course_id))
                self._conn.execute("UPDATE courses SET updated_at = ? WHERE id = ?", (_now(), course_id))
                self._conn.commit()
            except sqlite3.IntegrityError:
                self._conn.rollback()
                raise ValueError("duplicate") from None
            return self._get_course(course_id)

    def delete_course(self, course_id, *, archive=False) -> None:
        with self._lock:
            lectures = self._conn.execute("SELECT COUNT(*) FROM jobs WHERE course_id = ?", (course_id,)).fetchone()[0]
            docs = self._conn.execute("SELECT COUNT(*) FROM documents WHERE course_id = ?", (course_id,)).fetchone()[0]
            if lectures or docs:
                if not archive:
                    raise ValueError("not empty")
                self._conn.execute("UPDATE courses SET archived = 1, updated_at = ? WHERE id = ?", (_now(), course_id))
            else:
                self._conn.execute("DELETE FROM courses WHERE id = ?", (course_id,))
            self._conn.commit()

    def counts(self) -> dict[str, dict]:
        with self._lock:
            out = {r[0]: {"lectures": 0, "documents": 0} for r in self._conn.execute("SELECT id FROM courses")}
            for cid, n in self._conn.execute(
                    "SELECT course_id, COUNT(*) FROM jobs WHERE course_id IS NOT NULL GROUP BY course_id"):
                out.setdefault(cid, {"lectures": 0, "documents": 0})["lectures"] = n
            for cid, n in self._conn.execute("SELECT course_id, COUNT(*) FROM documents GROUP BY course_id"):
                out.setdefault(cid, {"lectures": 0, "documents": 0})["documents"] = n
            return out

    # ---- documents ----
    def _get_doc(self, doc_id) -> Document | None:
        row = self._conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
        return Document(**dict(row)) if row else None

    def create_document(self, *, course_id, title, filename, path, pages, size, sha256, doc_id=None) -> Document:
        did, now = doc_id or uuid.uuid4().hex[:12], _now()
        with self._lock:
            self._conn.execute(
                "INSERT INTO documents (id, course_id, title, filename, path, pages, size, sha256, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (did, course_id, title, filename, path, pages, size, sha256, now, now))
            self._conn.commit()
            return self._get_doc(did)

    def document(self, doc_id) -> Document | None:
        with self._lock:
            return self._get_doc(doc_id)

    def documents(self, course_id=None, pack_status=None) -> list[Document]:
        sql = f"SELECT {_DOC_LIST_COLS} FROM documents"
        args: list = []
        conds = []
        if course_id is not None:
            conds.append("course_id = ?"); args.append(course_id)
        if pack_status:
            ps = [x for x in str(pack_status).split(",") if x]
            conds.append(f"pack_status IN ({','.join('?' * len(ps))})"); args += ps
        if conds:
            sql += " WHERE " + " AND ".join(conds)
        sql += " ORDER BY created_at DESC, rowid DESC"
        with self._lock:
            return [Document(**dict(r)) for r in self._conn.execute(sql, args)]

    def find_document_by_sha(self, course_id, sha256) -> Document | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT id FROM documents WHERE course_id = ? AND sha256 = ? LIMIT 1", (course_id, sha256)).fetchone()
            return self._get_doc(row["id"]) if row else None

    def update_document(self, doc_id, **fields_) -> Document:
        unknown = set(fields_) - _DOC_FIELDS
        if unknown:
            raise ValueError(f"unknown fields: {sorted(unknown)}")
        if "pack_status" in fields_ and fields_["pack_status"] not in PACK_STATUSES:
            raise ValueError(f"bad pack_status: {fields_['pack_status']}")
        fields_.setdefault("updated_at", _now())
        with self._lock:
            assignments = ", ".join(f"{k} = ?" for k in fields_)
            self._conn.execute(f"UPDATE documents SET {assignments} WHERE id = ?", (*fields_.values(), doc_id))
            self._conn.commit()
            doc = self._get_doc(doc_id)
            if doc is None:
                raise KeyError(doc_id)
            return doc

    def delete_document(self, doc_id) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
            self._conn.commit()

    def sweep_orphans(self, docs_dir) -> None:
        """Drop rows that never got a file (empty path); remove stray *.part and old unreferenced PDFs."""
        import time
        from pathlib import Path
        with self._lock:
            self._conn.execute("DELETE FROM documents WHERE path IS NULL OR path = ''")
            self._conn.commit()
            known = {r["id"] for r in self._conn.execute("SELECT id FROM documents")}
            has_docs = self._conn.execute("SELECT 1 FROM documents LIMIT 1").fetchone() is not None
        try:
            root = Path(docs_dir)
            if not root.is_dir():
                return
            for p in list(root.glob("**/*.part")):
                try:
                    p.unlink()
                except OSError:
                    pass
            if not has_docs:  # DB may have been reset: never delete PDFs we can't account for
                return
            for p in list(root.glob("*/*.pdf")):
                try:
                    if p.stem not in known and time.time() - p.stat().st_mtime > 600:
                        p.unlink()
                except OSError:
                    pass
        except OSError:
            pass

    def next_pack(self) -> Document | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT id FROM documents WHERE pack_status = 'queued' ORDER BY created_at ASC, rowid ASC LIMIT 1"
            ).fetchone()
            return self._get_doc(row["id"]) if row else None

    def recover_packs(self) -> None:
        with self._lock:
            self._conn.execute("UPDATE documents SET pack_status = 'queued' WHERE pack_status = 'working'")
            self._conn.commit()
