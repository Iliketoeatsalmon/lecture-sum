"""Helpers shared by the sync write routers."""
from __future__ import annotations

import os
import re
from datetime import datetime

from fastapi import HTTPException
from fastapi.responses import JSONResponse

from .. import events, importers
from . import feed

_ID = re.compile(r"[0-9a-f]{12}")


def hexid(v, what: str = "id") -> str:
    if not isinstance(v, str) or not _ID.fullmatch(v):
        raise HTTPException(422, f"{what} ไม่ถูกต้อง")
    return v


def parse_ts(v) -> datetime:
    try:
        dt = datetime.fromisoformat(str(v).strip())
        return dt.astimezone()
    except (ValueError, OverflowError, OSError):
        raise HTTPException(422, "เวลาไม่ถูกต้อง") from None  # naive -> local


def too_big(msg="ข้อมูลใหญ่เกินไป"):
    return JSONResponse({"detail": msg}, status_code=413)


def ok(code: int, body: dict):
    events.bump()
    return JSONResponse(body, status_code=code)


def doc_name(title, orig: str) -> str:
    name = " ".join(((title or "").strip() or os.path.splitext(os.path.basename(orig))[0]).split())
    return (name or "slides")[:200].strip()


def store_pdf(catalog, tmp: str, course_id: str, name: str, orig: str, sha: str, size: int, did: str):
    """Shared by the multipart route and the upload finish: same validation and duplicate semantics."""
    doc, dup = importers.store_document(catalog, tmp, course_id, name, os.path.basename(orig), sha, size, did)
    if dup and doc.id == did:
        return feed.doc_dict(catalog, doc)
    if dup:
        return {**feed.doc_dict(catalog, doc), "duplicate": True}
    return ok(201, feed.doc_dict(catalog, doc))
