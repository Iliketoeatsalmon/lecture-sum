"""Sync schema: change log (seq cursor) fed by SQLite triggers, plus ink/devices/pair_codes."""
from __future__ import annotations

import secrets

TABLES = """
CREATE TABLE IF NOT EXISTS changes (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, entity TEXT NOT NULL, entity_id TEXT NOT NULL,
    op TEXT NOT NULL, at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ink (
    doc_id TEXT, page INTEGER, data BLOB NOT NULL, updated_at TEXT NOT NULL, device_id TEXT,
    PRIMARY KEY(doc_id, page)
);
CREATE TABLE IF NOT EXISTS devices (
    id TEXT PRIMARY KEY, name TEXT, token_hash TEXT UNIQUE, created_at TEXT, last_seen TEXT,
    revoked INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS pair_codes (
    code_hash TEXT PRIMARY KEY, expires_at REAL, used INTEGER DEFAULT 0
);
"""

_NOW = "strftime('%Y-%m-%dT%H:%M:%f','now','localtime')"


def _trigger(table: str, event: str, entity: str, op: str, ref: str, id_expr: str, when: str = "") -> str:
    id_expr = id_expr.replace("{r}", ref)
    return (f"CREATE TRIGGER IF NOT EXISTS sync_{table}_{event.lower()} AFTER {event} ON {table} {when} BEGIN "
            f"INSERT INTO changes(entity, entity_id, op, at) VALUES ('{entity}', {id_expr}, '{op}', {_NOW}); END;")


_PIN_WHEN = "WHEN EXISTS (SELECT 1 FROM jobs WHERE id = {r}.job_id)"


def _triggers() -> list[str]:
    out = []
    for table, entity, idx in (("courses", "course", "{r}.id"), ("documents", "document", "{r}.id"),
                               ("jobs", "job", "{r}.id"), ("ink", "ink", "{r}.doc_id || ':' || {r}.page")):
        out.append(_trigger(table, "INSERT", entity, "upsert", "NEW", idx))
        out.append(_trigger(table, "UPDATE", entity, "upsert", "NEW", idx))
        out.append(_trigger(table, "DELETE", entity, "delete", "OLD", idx))
    out.append(_trigger("pins", "INSERT", "job", "upsert", "NEW", "{r}.job_id", _PIN_WHEN.replace("{r}", "NEW")))
    out.append(_trigger("pins", "DELETE", "job", "upsert", "OLD", "{r}.job_id", _PIN_WHEN.replace("{r}", "OLD")))
    return out


_BACKFILL = (("course", "courses", "id"), ("document", "documents", "id"), ("job", "jobs", "id"),
             ("ink", "ink", "doc_id || ':' || page"))


def _backfill(db) -> None:
    """One-time: log existing rows as upserts so a fresh device sees pre-sync data. Caller holds db.lock."""
    c = db.conn
    c.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
    c.execute("INSERT OR IGNORE INTO meta (key, value) VALUES ('sync_epoch', ?)", (secrets.token_hex(8),))
    if c.execute("SELECT 1 FROM meta WHERE key = 'sync_backfilled'").fetchone():
        return
    for entity, table, expr in _BACKFILL:
        c.execute(f"INSERT INTO changes(entity, entity_id, op, at) SELECT '{entity}', {expr}, 'upsert', {_NOW} FROM {table}")
    c.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('sync_backfilled', '1')")


def install(db) -> None:
    """Idempotent. Call after catalog setup so courses/documents exist."""
    with db.lock:
        db.conn.executescript(TABLES)
        db.conn.execute("DROP TRIGGER IF EXISTS sync_pins_insert")
        db.conn.execute("DROP TRIGGER IF EXISTS sync_pins_delete")
        for t in _triggers():
            db.conn.execute(t)
        db.conn.execute("CREATE TRIGGER IF NOT EXISTS sync_documents_ink_cleanup AFTER DELETE ON documents "
                        "BEGIN DELETE FROM ink WHERE doc_id = OLD.id; END;")
        _backfill(db)
        db.conn.commit()


def latest_seq(db) -> int:
    with db.lock:
        return db.conn.execute("SELECT COALESCE(MAX(seq), 0) FROM changes").fetchone()[0]


def epoch(db) -> str:
    with db.lock:
        r = db.conn.execute("SELECT value FROM meta WHERE key = 'sync_epoch'").fetchone()
    return r[0] if r else ""


def min_seq(db) -> int:
    with db.lock:
        return db.conn.execute("SELECT COALESCE(MIN(seq), 0) FROM changes").fetchone()[0]
