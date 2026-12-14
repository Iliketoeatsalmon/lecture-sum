"""Authenticated write routes of the sync API: client-id creates, resumable uploads, pack, ink."""
from __future__ import annotations

import hashlib
import os
import re
from contextlib import ExitStack
import tempfile
from datetime import datetime

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response

from .. import events, importers
from ..importers import _unlink
from ..api_courses import _check, course_dict
from ..api_docs import MAX_BYTES as MAX_PDF
from ..api_jobs import check_lang, check_type, job_to_dict
from . import feed, uploads

AUDIO_EXTS = {"m4a", "mp3", "wav", "aac", "webm", "ogg", "opus", "flac", "mp4", "caf", "aiff"}

MAX_INK = 5 * 1024 * 1024
MAX_PINS = 500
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


def _too_big(msg="ข้อมูลใหญ่เกินไป"):
    return JSONResponse({"detail": msg}, status_code=413)


async def read_capped(request: Request, cap: int):
    """Read the body with a running byte cap; None when exceeded."""
    buf, n = bytearray(), 0
    async for chunk in request.stream():
        n += len(chunk)
        if n > cap:
            return None
        buf += chunk
    return bytes(buf)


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


def make_router(db, catalog, worker, require) -> APIRouter:
    r = APIRouter(prefix="/sync/v1")

    def ok(code: int, body: dict):
        events.bump()
        return JSONResponse(body, status_code=code)

    # ---- courses
    @r.post("/courses")
    def create_course(body: dict):
        cid = hexid(body.get("id"))
        existing = catalog.course(cid)
        if existing:
            return course_dict(existing, catalog.counts())
        name = _check(body.get("name"), body.get("color"), need_name=True)
        clash = catalog.course_by_name(name)
        if clash:
            return JSONResponse({"detail": "ชื่อวิชานี้มีอยู่แล้ว", "id": clash.id}, status_code=409)
        try:
            c = catalog.create_course(name, body.get("color"), course_id=cid)
        except ValueError:
            again = catalog.course(cid)
            if again:
                return course_dict(again, catalog.counts())
            clash = catalog.course_by_name(name)
            return JSONResponse({"detail": "ชื่อวิชานี้มีอยู่แล้ว", "id": clash.id if clash else None}, status_code=409)
        return ok(201, course_dict(c, catalog.counts()))

    # ---- documents
    @r.post("/courses/{course_id}/documents")
    async def create_doc(course_id: str, file: UploadFile = File(...), id: str = Form(...),
                         title: str | None = Form(None)):
        did = hexid(id)
        existing = catalog.document(did)
        if existing:
            return feed.doc_dict(catalog, existing)
        if catalog.course(course_id) is None:
            raise HTTPException(404, "ไม่พบวิชานี้")
        orig = file.filename or "slides.pdf"
        name = " ".join(((title or "").strip() or os.path.splitext(os.path.basename(orig))[0]).split())
        name = (name or "slides")[:200].strip()
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".pdf")
        h, size = hashlib.sha256(), 0
        try:
            with tmp:
                while chunk := await file.read(1024 * 1024):
                    size += len(chunk)
                    if size > MAX_PDF:
                        return _too_big("ไฟล์ใหญ่เกินไป (สูงสุด 200 MB)")
                    h.update(chunk)
                    await run_in_threadpool(tmp.write, chunk)
            doc, dup = await run_in_threadpool(importers.store_document, catalog, tmp.name, course_id, name,
                                               os.path.basename(orig), h.hexdigest(), size, did)
        finally:
            _unlink(tmp.name)
        if dup and doc.id == did:
            return feed.doc_dict(catalog, doc)
        if dup:
            return {**feed.doc_dict(catalog, doc), "duplicate": True}
        return ok(201, feed.doc_dict(catalog, doc))

    @r.post("/documents/{doc_id}/pack")
    def pack(doc_id: str):
        d = catalog.document(doc_id)
        if d is None:
            raise HTTPException(404, "ไม่พบเอกสาร")
        if d.pack_status in ("queued", "working"):
            raise HTTPException(409, "กำลังสรุปอยู่")
        d = catalog.update_document(doc_id, pack_status="queued", pack_error=None)
        events.bump()
        if worker is not None:
            worker.wake()
        return feed.doc_dict(catalog, d)

    # ---- resumable uploads
    @r.get("/uploads/{upload_id}")
    def upload_status(upload_id: str):
        return {"offset": uploads.offset(hexid(upload_id, "upload_id"))}

    @r.put("/uploads/{upload_id}")
    async def upload_chunk(upload_id: str, request: Request, offset: int = 0):
        hexid(upload_id, "upload_id")
        data = await read_capped(request, uploads.MAX_CHUNK)
        if data is None:
            return _too_big("chunk ใหญ่เกิน 8 MB")
        try:
            new = await run_in_threadpool(uploads.append, upload_id, offset, data)
        except uploads.OffsetMismatch as e:
            return JSONResponse({"offset": e.offset}, status_code=409)
        except uploads.TooLarge:
            return _too_big("ไฟล์ใหญ่เกิน 2 GB")
        return {"offset": new}

    @r.post("/uploads/{upload_id}/finish")
    async def finish(upload_id: str, body: dict):
        hexid(upload_id, "upload_id")
        if body.get("kind") != "job":
            raise HTTPException(422, "kind ไม่ถูกต้อง")
        jid, course_id = hexid(body.get("id")), hexid(body.get("course_id"), "course_id")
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

        return await run_in_threadpool(run)

    # ---- ink
    def _need_doc(doc_id: str):
        d = catalog.document(doc_id)
        if d is None:
            raise HTTPException(404, "ไม่พบเอกสาร")
        return d

    @r.get("/documents/{doc_id}/ink")
    def ink_list(doc_id: str):
        _need_doc(doc_id)
        with db.lock:
            rows = db.conn.execute("SELECT page, updated_at, length(data) AS n FROM ink WHERE doc_id=? ORDER BY page",
                                   (doc_id,)).fetchall()
        return [{"page": x["page"], "updated_at": x["updated_at"], "size": x["n"]} for x in rows]

    @r.get("/documents/{doc_id}/ink/{page}")
    def ink_get(doc_id: str, page: int):
        _need_doc(doc_id)
        with db.lock:
            row = db.conn.execute("SELECT data, updated_at FROM ink WHERE doc_id=? AND page=?",
                                  (doc_id, page)).fetchone()
        if row is None:
            raise HTTPException(404, "ไม่พบหมึก")
        return Response(bytes(row["data"]), media_type="application/octet-stream",
                        headers={"X-Updated-At": row["updated_at"]})

    @r.put("/documents/{doc_id}/ink/{page}")
    async def ink_put(doc_id: str, page: int, request: Request, did: str = Depends(require),
                      x_updated_at: str | None = Header(None)):
        if not x_updated_at:
            raise HTTPException(422, "ต้องมี X-Updated-At")
        incoming = parse_ts(x_updated_at)
        doc = _need_doc(doc_id)
        if page < 1 or page > doc.pages:
            raise HTTPException(422, "หน้าไม่ถูกต้อง")
        data = await read_capped(request, MAX_INK)
        if data is None:
            return _too_big("ink ใหญ่เกิน 5 MB")

        def write():
            with db.lock:
                row = db.conn.execute("SELECT updated_at FROM ink WHERE doc_id=? AND page=?",
                                      (doc_id, page)).fetchone()
                if row:
                    try:
                        if parse_ts(row["updated_at"]) > incoming:
                            return row["updated_at"]
                    except HTTPException:
                        pass
                db.conn.execute(
                    "INSERT INTO ink (doc_id, page, data, updated_at, device_id) VALUES (?,?,?,?,?) "
                    "ON CONFLICT(doc_id, page) DO UPDATE SET data=excluded.data, updated_at=excluded.updated_at, "
                    "device_id=excluded.device_id", (doc_id, page, data, x_updated_at.strip(), did))
                db.conn.commit()
            return None

        newer = await run_in_threadpool(write)
        if newer is not None:
            return JSONResponse({"updated_at": newer}, status_code=409)
        events.bump()
        return {"page": page, "updated_at": x_updated_at.strip(), "size": len(data)}

    @r.delete("/documents/{doc_id}/ink/{page}")
    def ink_delete(doc_id: str, page: int):
        _need_doc(doc_id)
        with db.lock:
            cur = db.conn.execute("DELETE FROM ink WHERE doc_id=? AND page=?", (doc_id, page))
            db.conn.commit()
        if cur.rowcount == 0:
            raise HTTPException(404, "ไม่พบหมึก")
        events.bump()
        return {"ok": True}

    return r

