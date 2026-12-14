"""Authenticated read routes of the sync API."""
from __future__ import annotations

import asyncio
import time

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pathlib import Path

from .. import events, storage
from ..api_courses import course_dict
from ..api_jobs import job_to_dict
from . import feed
from .schema import latest_seq


def make_router(db, catalog) -> APIRouter:
    r = APIRouter(prefix="/sync/v1")

    @r.get("/changes")
    async def changes(since: int = 0, limit: int = 500, wait: float = 0):
        wait = max(0.0, min(wait, 25.0))
        v0, s0 = events.version(), latest_seq(db)
        out = await asyncio.to_thread(feed.changes, db, catalog, since, limit)
        end = time.monotonic() + wait
        while not out["items"] and time.monotonic() < end:
            await asyncio.sleep(0.25)
            if events.version() != v0 or latest_seq(db) != s0:
                v0, s0 = events.version(), latest_seq(db)
                out = await asyncio.to_thread(feed.changes, db, catalog, since, limit)
        return out

    @r.get("/courses")
    def courses():
        counts = catalog.counts()
        return [course_dict(c, counts) for c in catalog.courses(include_archived=True)]

    @r.get("/jobs/{job_id}")
    def job(job_id: str):
        j = db.get(job_id)
        if j is None:
            raise HTTPException(404, "ไม่พบงานนี้")
        return feed.scrub(job_to_dict(j, db, include_segments=True))

    @r.get("/jobs/{job_id}/audio")
    def audio(job_id: str):
        j = db.get(job_id)
        if j is None or not storage.is_reachable(j.audio_path):
            raise HTTPException(404, "ไม่พบไฟล์เสียง")
        return FileResponse(j.audio_path, media_type=j.mime or None)

    @r.get("/documents/{doc_id}")
    def document(doc_id: str):
        d = catalog.document(doc_id)
        if d is None:
            raise HTTPException(404, "ไม่พบเอกสาร")
        return feed.doc_dict(catalog, d, with_pack=True)

    @r.get("/documents/{doc_id}/file")
    def doc_file(doc_id: str):
        d = catalog.document(doc_id)
        if d is None or not d.path or not Path(d.path).is_file():
            raise HTTPException(404, "ไม่พบไฟล์")
        return FileResponse(d.path, media_type="application/pdf")

    return r
