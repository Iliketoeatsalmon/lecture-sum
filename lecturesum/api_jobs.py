"""Job routes: import, list, patch, delete, retry, audio, peaks."""
from __future__ import annotations

import os
import tempfile
import re
import subprocess
from dataclasses import fields as dc_fields
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse

from . import config, core, peaks, storage
from .catalog import Catalog
from .db import DB, Job
from .worker import Worker

BUSY = ("transcribing", "summarizing", "recording")


_LANG_RE = re.compile(r"^[a-z]{2}$")


def check_type(v) -> None:
    if v not in core.TYPES:
        raise HTTPException(422, "ชนิดงานไม่ถูกต้อง")


def check_lang(v) -> None:
    if v is not None and v != "auto" and not _LANG_RE.match(str(v)):
        raise HTTPException(422, "ภาษาไม่ถูกต้อง")


def job_to_dict(job: Job, db: DB, *, include_segments: bool = False) -> dict:
    d = {f.name: getattr(job, f.name) for f in dc_fields(Job) if f.name != "segments"}
    if include_segments:
        d["segments"] = job.segments
    d["segment_count"] = len(job.segments) if job.segments is not None else job.segment_count
    d["audio_reachable"] = storage.is_reachable(job.audio_path)
    d["pins"] = db.pins(job.id)
    return d


def _unlink(p) -> None:
    try:
        os.unlink(p)
    except OSError:
        pass


def make_router(db: DB, worker: Worker, catalog: Catalog | None = None) -> APIRouter:
    from .api_courses import resolve_course
    catalog = catalog or Catalog(db)
    r = APIRouter(prefix="/api")

    def need(job_id: str) -> Job:
        job = db.get(job_id)
        if job is None:
            raise HTTPException(404, "ไม่พบงานนี้")
        return job

    def _import(tmp_name, title, type, course, lang, use_local=False, course_id=None):
        _, duration = core.probe_audio(tmp_name)
        if not duration or duration <= 0:
            return JSONResponse({"detail": "อ่านไฟล์เสียงไม่ได้"}, status_code=422)
        cfg = config.load()
        audio_dir = config.DEFAULTS["audio_dir"] if use_local else cfg["audio_dir"]
        cid, cname = resolve_course(catalog, course_id, course)
        job = db.create_job(title=title, type=type, course=cname, course_id=cid,
                            lang=lang or cfg["default_lang"], audio_path=None,
                            status="queued", duration=duration)
        try:
            dst = storage.import_file(Path(tmp_name), audio_dir, job.id)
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
        return job_to_dict(job, db)

    @r.post("/jobs")
    async def create_job(file: UploadFile = File(...), title: str | None = Form(None),
                         type: str = Form("lecture"), course: str | None = Form(None),
                         lang: str | None = Form(None), use_local: int = Form(0),
                         course_id: str | None = Form(None)):
        check_type(type)
        check_lang(lang)
        if course_id and catalog.course(course_id) is None:
            raise HTTPException(422, "ไม่พบวิชานี้")
        orig = file.filename or "audio"
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=Path(orig).suffix)
        try:
            with tmp:
                while chunk := await file.read(1024 * 1024):
                    await run_in_threadpool(tmp.write, chunk)
            return await run_in_threadpool(
                _import, tmp.name, title or Path(orig).stem, type, course or None, lang, bool(use_local), course_id or None)
        finally:
            _unlink(tmp.name)

    @r.get("/jobs")
    def list_jobs(type: str | None = None, course: str | None = None, limit: int = 50):
        limit = max(1, min(limit, 500))
        return [job_to_dict(j, db) for j in db.list(type=type, course=course, limit=limit)]

    @r.get("/jobs/{job_id}")
    def get_job(job_id: str, include_segments: int = 1):
        return job_to_dict(need(job_id), db, include_segments=bool(include_segments))

    @r.patch("/jobs/{job_id}")
    def patch_job(job_id: str, body: dict):
        need(job_id)
        fields = {k: v for k, v in body.items() if k in ("title", "course", "type", "lang")}
        if "course" in body or body.get("course_id"):
            cid, cname = resolve_course(catalog, body.get("course_id"), body.get("course"))
            fields["course"], fields["course_id"] = cname, cid
        if "type" in fields:
            check_type(fields["type"])
        if "lang" in fields:
            check_lang(fields["lang"])
        return job_to_dict(db.update(job_id, **fields), db)

    @r.delete("/jobs/{job_id}")
    def delete_job(job_id: str, delete_audio: int = 0):
        job = need(job_id)
        if job.status in BUSY:
            raise HTTPException(409, "งานนี้กำลังทำอยู่")
        if delete_audio and job.audio_path and storage.is_reachable(job.audio_path):
            _unlink(job.audio_path)
        db.delete(job_id)
        return {"ok": True}

    @r.post("/jobs/{job_id}/retry")
    def retry_job(job_id: str):
        job = need(job_id)
        if job.status not in ("error", "interrupted", "done"):
            raise HTTPException(409, "งานนี้กำลังทำอยู่")
        worker.retry(job_id)
        worker.wake()
        return job_to_dict(need(job_id), db)

    @r.get("/jobs/{job_id}/audio")
    def audio(job_id: str):
        job = need(job_id)
        if not storage.is_reachable(job.audio_path):
            raise HTTPException(404, "ไม่พบไฟล์เสียง")
        return FileResponse(job.audio_path, media_type=job.mime or None)

    @r.get("/jobs/{job_id}/peaks")
    def job_peaks(job_id: str):
        job = need(job_id)
        data = db.get_peaks(job_id)
        if data is None:
            if not storage.is_reachable(job.audio_path):
                raise HTTPException(404, "ไม่พบไฟล์เสียง")
            try:
                data = peaks.compute(job.audio_path, n=600)
            except subprocess.TimeoutExpired:
                raise HTTPException(422, "อ่านคลื่นเสียงไม่ได้: หมดเวลา")
            except RuntimeError as e:
                raise HTTPException(422, f"อ่านคลื่นเสียงไม่ได้: {e}")
            db.set_peaks(job_id, data)
        return {"peaks": data, "duration": job.duration}

    return r
