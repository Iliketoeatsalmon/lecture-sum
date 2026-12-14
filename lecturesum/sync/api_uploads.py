"""Resumable uploads (streamed PUT straight into the .part file) and their finish step."""
from __future__ import annotations

import hashlib
from contextlib import ExitStack

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from starlette.requests import ClientDisconnect

from .. import importers
from ..api_docs import MAX_BYTES as MAX_PDF
from ..api_jobs import check_lang, check_type, job_to_dict
from . import feed, uploads
from .common import doc_name, hexid, ok, parse_ts, store_pdf, too_big

AUDIO_EXTS = {"m4a", "mp3", "wav", "aac", "webm", "ogg", "opus", "flac", "mp4", "caf", "aiff"}
MAX_PINS = 500


def _pins(raw) -> list[dict]:
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > MAX_PINS:
        raise HTTPException(422, "pins ไม่ถูกต้อง")
    out = []
    for p in raw:
        try:
            t, label = float(p["t"]), p.get("label", "")
        except (TypeError, KeyError, ValueError, AttributeError):
            raise HTTPException(422, "pins ไม่ถูกต้อง") from None
        if not isinstance(label, str) or len(label) > 200 or t != t or t in (float("inf"), float("-inf")):
            raise HTTPException(422, "pins ไม่ถูกต้อง")
        out.append({"t": t, "label": label})
    return out


def _busy(upload_id: str):
    return JSONResponse({"detail": "busy", "offset": uploads.offset(upload_id)}, status_code=409)


def _sha(path) -> tuple[str, int]:
    h, n = hashlib.sha256(), 0
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
            n += len(chunk)
    return h.hexdigest(), n


def make_router(db, catalog, worker) -> APIRouter:
    r = APIRouter(prefix="/sync/v1")

    @r.get("/uploads/{upload_id}")
    def upload_status(upload_id: str):
        return {"offset": uploads.offset(hexid(upload_id, "upload_id"))}

    @r.put("/uploads/{upload_id}")
    async def upload_chunk(upload_id: str, request: Request, offset: int = 0):
        hexid(upload_id, "upload_id")
        if not uploads.acquire(upload_id):
            return _busy(upload_id)
        try:
            cur = uploads.offset(upload_id)
            if offset != cur:
                return JSONResponse({"offset": cur}, status_code=409)
            f = await run_in_threadpool(uploads.open_part, upload_id)
            try:
                async for chunk in request.stream():
                    if cur + len(chunk) > uploads.MAX_TOTAL:
                        return too_big("ไฟล์ใหญ่เกิน 2 GB")
                    await run_in_threadpool(f.write, chunk)
                    cur += len(chunk)
            except ClientDisconnect:
                return JSONResponse({"offset": cur}, status_code=499)
            finally:
                f.close()
            return {"offset": cur}
        finally:
            uploads.release(upload_id)

    @r.post("/uploads/{upload_id}/finish")
    async def finish(upload_id: str, body: dict):
        hexid(upload_id, "upload_id")
        kind = body.get("kind")
        if kind not in ("job", "document"):
            raise HTTPException(422, "kind ไม่ถูกต้อง")
        eid, course_id = hexid(body.get("id")), hexid(body.get("course_id"), "course_id")
        if kind == "document":
            work = _finish_document(upload_id, eid, course_id, body)
        else:
            work = _finish_job(upload_id, eid, course_id, body)
        if not uploads.acquire(upload_id):
            return _busy(upload_id)
        try:
            return await run_in_threadpool(work)
        finally:
            uploads.release(upload_id)

    def _finish_document(upload_id, did, course_id, body):
        title = body.get("title")
        if title is not None and not isinstance(title, str):
            raise HTTPException(422, "title ไม่ถูกต้อง")
        name = doc_name(title, "slides.pdf")

        def run():
            with uploads.upload_lock(upload_id):
                existing = catalog.document(did)
                if existing:
                    uploads.discard(upload_id)
                    return feed.doc_dict(catalog, existing)
                if catalog.course(course_id) is None:
                    raise HTTPException(404, "ไม่พบวิชานี้")
                part = uploads.part_path(upload_id)
                if not part.is_file():
                    raise HTTPException(404, "ไม่พบไฟล์ที่อัปโหลด")
                sha, size = _sha(part)
                if size > MAX_PDF:
                    return too_big("ไฟล์ใหญ่เกินไป (สูงสุด 200 MB)")
                out = store_pdf(catalog, str(part), course_id, name, "slides.pdf", sha, size, did)
                uploads.discard(upload_id)
                return out
        return run

    def _finish_job(upload_id, jid, course_id, body):
        typ, lang = body.get("type") or "lecture", body.get("lang")
        check_type(typ)
        check_lang(lang)
        pins = _pins(body.get("pins"))
        ext = str(body.get("ext") or "m4a").lower().lstrip(".")
        if ext not in AUDIO_EXTS:
            raise HTTPException(422, "ext ไม่ถูกต้อง")
        created = None
        if body.get("recorded_at"):
            created = parse_ts(body["recorded_at"]).replace(tzinfo=None).isoformat(timespec="microseconds")
        title = " ".join(str(body.get("title") or "").split())[:200] or "Recording"

        def run():
            with ExitStack() as st:
                for lk in sorted((uploads.upload_lock(upload_id), uploads.lock_for("j" + jid)), key=id):
                    st.enter_context(lk)
                existing = db.get(jid)
                if existing:
                    uploads.discard(upload_id)
                    return JSONResponse(feed.scrub(job_to_dict(existing, db)))
                if catalog.course(course_id) is None:
                    raise HTTPException(404, "ไม่พบวิชานี้")
                part = uploads.part_path(upload_id)
                if not part.is_file():
                    raise HTTPException(404, "ไม่พบไฟล์ที่อัปโหลด")
                job = importers.import_audio(db, catalog, worker, str(part), title, typ, None, lang,
                                             bool(body.get("use_local")), course_id, jid, created, pins, ext)
                if isinstance(job, JSONResponse):
                    return job
                uploads.discard(upload_id)
                return ok(201, feed.scrub(job_to_dict(job, db)))
        return run

    return r
