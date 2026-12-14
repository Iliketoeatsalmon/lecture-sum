"""Shared import pipelines (audio -> job, PDF -> document) used by the main API and the sync API."""
from __future__ import annotations

import os
import shutil
import sqlite3
import uuid
from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import JSONResponse

from . import config, core, paths, pdfinfo, storage


def _unlink(p) -> None:
    try:
        os.unlink(p)
    except OSError:
        pass


def import_audio(db, catalog, worker, tmp_name, title, type, course, lang, use_local=False,
                 course_id=None, job_id=None, created_at=None, pins=None, ext=None):
    """Probe audio, allocate storage, create the job, wake the worker.
    Returns a Job, or a JSONResponse on failure."""
    from .api_courses import resolve_course
    _, duration = core.probe_audio(tmp_name)
    if not duration or duration <= 0:
        return JSONResponse({"detail": "อ่านไฟล์เสียงไม่ได้"}, status_code=422)
    cfg = config.load()
    audio_dir = config.DEFAULTS["audio_dir"] if use_local else cfg["audio_dir"]
    cid, cname = resolve_course(catalog, course_id, course)
    try:
        job = db.create_job(title=title, type=type, course=cname, course_id=cid,
                            lang=lang or cfg["default_lang"], audio_path=None,
                            status="queued", duration=duration, job_id=job_id, created_at=created_at)
    except sqlite3.IntegrityError:
        existing = db.get(job_id) if job_id else None
        if existing is None:
            raise
        return existing  # lost a same-id race: idempotent
    try:
        dst = storage.import_file(Path(tmp_name), audio_dir, job.id, ext)
        for p in pins or []:
            db.add_pin(job.id, p["t"], p["label"])
        job = db.update(job.id, audio_path=str(dst))
    except storage.StorageUnavailable:
        db.delete(job.id)
        return JSONResponse({"detail": "ที่เก็บเสียงไม่พร้อม",
                             "storage": storage.status(audio_dir).to_dict()}, status_code=409)
    except OSError as e:
        db.delete(job.id)
        return JSONResponse({"detail": f"บันทึกไฟล์ไม่สำเร็จ: {e}"}, status_code=507)
    except BaseException:
        db.delete(job.id)
        raise
    worker.wake()
    return job


def store_document(catalog, tmp, course_id, title, filename, sha, size, doc_id=None):
    """Validate the PDF and store it. Returns (Document, duplicate_flag)."""
    try:
        info = pdfinfo.inspect(tmp)
    except pdfinfo.PdfError as e:
        raise HTTPException(422, str(e)) from None
    dup = catalog.find_document_by_sha(course_id, sha)
    if dup:
        return dup, True
    did = doc_id or uuid.uuid4().hex[:12]
    dest = paths.home() / "documents" / course_id / f"{did}.pdf"
    part = dest.with_name(f"{did}.{uuid.uuid4().hex[:8]}.part")
    replaced = False
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(tmp, part)
        if doc_id and catalog.document(did):
            _unlink(part)
            return catalog.document(did), True
        os.replace(part, dest)
        replaced = True
        doc = catalog.create_document(course_id=course_id, title=title, filename=filename, path=str(dest),
                                      pages=info["pages"], size=size, sha256=sha, doc_id=did)
    except sqlite3.IntegrityError:
        existing = catalog.document(did)  # winner owns dest: leave it alone
        if existing is None:
            _unlink(dest)
            raise
        return existing, True
    except BaseException:
        _unlink(part)
        if replaced:
            _unlink(dest)
        raise
    return doc, False
