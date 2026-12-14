"""Authenticated write routes of the sync API: client-id creates, pack, ink."""
from __future__ import annotations

import hashlib
import tempfile
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response

from .. import events
from ..importers import _unlink
from ..api_courses import _check
from ..api_docs import MAX_BYTES as MAX_PDF
from . import feed
from .common import doc_name, hexid, ok, parse_ts, store_pdf, too_big

MAX_INK = 5 * 1024 * 1024


async def read_capped(request: Request, cap: int):
    """Read the body with a running byte cap; None when exceeded."""
    buf, n = bytearray(), 0
    async for chunk in request.stream():
        n += len(chunk)
        if n > cap:
            return None
        buf += chunk
    return bytes(buf)


def make_router(db, catalog, worker, require) -> APIRouter:
    r = APIRouter(prefix="/sync/v1")

    # ---- courses
    @r.post("/courses")
    def create_course(body: dict):
        cid = hexid(body.get("id"))
        existing = catalog.course(cid)
        if existing:
            return feed.course_out(existing)
        name = _check(body.get("name"), body.get("color"), need_name=True)
        clash = catalog.course_by_name(name)
        if clash:
            return JSONResponse({"detail": "ชื่อวิชานี้มีอยู่แล้ว", "id": clash.id}, status_code=409)
        try:
            c = catalog.create_course(name, body.get("color"), course_id=cid)
        except ValueError:
            again = catalog.course(cid)
            if again:
                return feed.course_out(again)
            clash = catalog.course_by_name(name)
            return JSONResponse({"detail": "ชื่อวิชานี้มีอยู่แล้ว", "id": clash.id if clash else None}, status_code=409)
        return ok(201, feed.course_out(c))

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
        name = doc_name(title, orig)
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".pdf")
        h, size = hashlib.sha256(), 0
        try:
            with tmp:
                while chunk := await file.read(1024 * 1024):
                    size += len(chunk)
                    if size > MAX_PDF:
                        return too_big("ไฟล์ใหญ่เกินไป (สูงสุด 200 MB)")
                    h.update(chunk)
                    await run_in_threadpool(tmp.write, chunk)
            return await run_in_threadpool(store_pdf, catalog, tmp.name, course_id, name, orig, h.hexdigest(),
                                           size, did)
        finally:
            _unlink(tmp.name)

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
        if incoming > datetime.now().astimezone() + timedelta(days=1):
            raise HTTPException(422, "X-Updated-At อยู่ในอนาคตเกินไป")
        doc = _need_doc(doc_id)
        if page < 1 or page > doc.pages:
            raise HTTPException(422, "หน้าไม่ถูกต้อง")
        data = await read_capped(request, MAX_INK)
        if data is None:
            return too_big("ink ใหญ่เกิน 5 MB")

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

