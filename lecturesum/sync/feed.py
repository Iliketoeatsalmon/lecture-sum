"""Change feed: collapse the raw `changes` log into one item per entity."""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime

from ..api_courses import course_dict
from ..api_jobs import job_to_dict
from . import schema


PRIVATE = ("path", "note_path", "audio_path", "transcript_note_path")


def scrub(d: dict) -> dict:
    return {k: v for k, v in d.items() if k not in PRIVATE}


def doc_dict(catalog, d, *, with_pack: bool = False) -> dict:
    out = asdict(d)
    if not with_pack:
        out.pop("pack_md", None)
    return scrub(out)


def course_out(c) -> dict:
    """Course for sync payloads: no denormalised counts (the client derives them from course_id)."""
    out = course_dict(c)
    out.pop("lecture_count", None)
    out.pop("document_count", None)
    return out


def _course(catalog, eid: str):
    c = catalog.course(eid)
    return course_out(c) if c else None


def _data(db, catalog, entity: str, eid: str):
    if entity == "course":
        return _course(catalog, eid)
    if entity == "document":
        d = catalog.document(eid)
        return doc_dict(catalog, d) if d else None
    if entity == "job":
        js = db.list_by_ids([eid])
        return scrub(job_to_dict(js[0], db)) if js else None
    if entity == "ink":
        doc_id, _, page = eid.rpartition(":")
        with db.lock:
            r = db.conn.execute("SELECT updated_at, length(data) AS n FROM ink WHERE doc_id=? AND page=?",
                                (doc_id, int(page) if page.isdigit() else -1)).fetchone()
        return {"doc_id": doc_id, "page": int(page), "updated_at": r["updated_at"], "size": r["n"]} if r else None
    return None


def server_time() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _meta(db) -> dict:
    return {"epoch": schema.epoch(db), "server_time": server_time()}


def changes(db, catalog, since: int, limit: int = 500) -> dict:
    limit = max(1, min(int(limit), 1000))
    meta = _meta(db)
    latest = schema.latest_seq(db)
    if since > latest or (since > 0 and since < schema.min_seq(db) - 1):
        return {"reset": True, **meta, "cursor": 0, "more": True, "items": []}
    with db.lock:
        rows = db.conn.execute("SELECT seq, entity, entity_id, op FROM changes WHERE seq>? ORDER BY seq LIMIT ?",
                               (since, limit + 1)).fetchall()
    more = len(rows) > limit
    rows = rows[:limit]
    last: dict[tuple, tuple] = {}
    for r in rows:
        last.pop((r["entity"], r["entity_id"]), None)
        last[(r["entity"], r["entity_id"])] = (r["seq"], r["op"])
    items = []
    for (entity, eid), (_, op) in sorted(last.items(), key=lambda kv: kv[1][0]):
        data = None if op == "delete" else _data(db, catalog, entity, eid)
        items.append({"entity": entity, "id": eid, "op": "upsert" if data is not None else "delete", "data": data})
    return {"reset": False, **meta, "cursor": rows[-1]["seq"] if rows else since, "more": more, "items": items}
