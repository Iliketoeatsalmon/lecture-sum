"""Document (slide PDF) routes: import, list, detail, rename, delete, serve."""
from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import uuid
from dataclasses import asdict
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse

from . import events, paths, pdfinfo
from .catalog import Catalog, Document

MAX_BYTES = 200 * 1024 * 1024


def _unlink(p) -> None:
    try:
        os.unlink(p)
    except OSError:
        pass


def _write(tmp, h, chunk) -> None:
    h.update(chunk)
    tmp.write(chunk)


def make_router(catalog: Catalog, worker=None) -> APIRouter:
    r = APIRouter(prefix="/api")

    def dd(d: Document) -> dict:
        c = catalog.course(d.course_id)
        return {**asdict(d), "course_name": c.name if c else None}

    def need(doc_id: str) -> Document:
        d = catalog.document(doc_id)
        if d is None:
            raise HTTPException(404, "ไม่พบเอกสาร")
        return d

    def _store(tmp: str, course_id: str, title: str, filename: str, sha: str, size: int):
        try:
            info = pdfinfo.inspect(tmp)
        except pdfinfo.PdfError as e:
            raise HTTPException(422, str(e)) from None
        dup = catalog.find_document_by_sha(course_id, sha)
        if dup:
            return {**dd(dup), "duplicate": True}
        did = uuid.uuid4().hex[:12]
        dest = paths.home() / "documents" / course_id / f"{did}.pdf"
        part = dest.with_name(dest.name + ".part")
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(tmp, part)
            os.replace(part, dest)
            doc = catalog.create_document(course_id=course_id, title=title, filename=filename, path=str(dest),
                                          pages=info["pages"], size=size, sha256=sha, doc_id=did)
        except BaseException:
            _unlink(part)
            _unlink(dest)
            raise
        return dd(doc)

    @r.post("/courses/{course_id}/documents")
    async def import_doc(course_id: str, file: UploadFile = File(...), title: str | None = Form(None)):
        if catalog.course(course_id) is None:
            raise HTTPException(404, "ไม่พบวิชานี้")
        orig = file.filename or "slides.pdf"
        name = " ".join(((title or "").strip() or Path(orig).stem).split())
        name = (name or "slides")[:200].strip()
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".pdf")
        h, size = hashlib.sha256(), 0
        try:
            with tmp:
                while chunk := await file.read(1024 * 1024):
                    size += len(chunk)
                    if size > MAX_BYTES:
                        return JSONResponse({"detail": "ไฟล์ใหญ่เกินไป (สูงสุด 200 MB)"}, status_code=413)
                    await run_in_threadpool(_write, tmp, h, chunk)
            return await run_in_threadpool(_store, tmp.name, course_id, name, orig, h.hexdigest(), size)
        finally:
            _unlink(tmp.name)

    @r.get("/documents")
    def list_docs(course_id: str | None = None, pack_status: str | None = None):
        return [dd(d) for d in catalog.documents(course_id, pack_status)]

    @r.get("/documents/{doc_id}")
    def detail(doc_id: str):
        return dd(need(doc_id))

    @r.patch("/documents/{doc_id}")
    def patch(doc_id: str, body: dict):
        need(doc_id)
        t = " ".join(str(body.get("title") or "").split())
        if not t or len(t) > 200:
            raise HTTPException(422, "ชื่อเอกสารไม่ถูกต้อง")
        return dd(catalog.update_document(doc_id, title=t))

    @r.delete("/documents/{doc_id}")
    def delete(doc_id: str):
        d = need(doc_id)
        if d.pack_status in ("queued", "working"):
            raise HTTPException(409, "กำลังสรุปอยู่")
        catalog.delete_document(doc_id)
        _unlink(d.path)
        return {"ok": True}

    @r.post("/documents/{doc_id}/pack")
    def pack(doc_id: str):
        d = need(doc_id)
        if d.pack_status in ("queued", "working"):
            raise HTTPException(409, "กำลังสรุปอยู่")
        d = catalog.update_document(doc_id, pack_status="queued", pack_error=None)
        events.bump()
        if worker is not None:
            worker.wake()
        return dd(d)

    @r.get("/documents/{doc_id}/file")
    def file(doc_id: str):
        d = need(doc_id)
        if not d.path or not Path(d.path).is_file():
            raise HTTPException(404, "ไม่พบไฟล์")
        # ไม่ใส่ Content-Security-Policy: sandbox — WebKit (WKWebView) ไม่ render PDF ใน sandboxed document
        # (หน้าจะขาวว่าง) และ PDF viewer ของ WebKit ไม่รัน JavaScript ใน PDF อยู่แล้ว
        return FileResponse(d.path, media_type="application/pdf", headers={
            "Content-Disposition": 'inline; filename="doc.pdf"',
            "X-Content-Type-Options": "nosniff"})

    return r
