"""Recording API: chunked upload while recording, keep-awake via caffeinate."""
from __future__ import annotations

import errno
import os
import subprocess
import threading
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import config, core, events, storage
from .api_jobs import job_to_dict
from .db import DB, Job
from .worker import Worker

_caf_lock = threading.Lock()
_caf_count = 0
_caf_proc: subprocess.Popen | None = None


def start_caffeinate() -> None:
    global _caf_count, _caf_proc
    with _caf_lock:
        _caf_count += 1
        if _caf_proc is None or _caf_proc.poll() is not None:
            try:
                _caf_proc = subprocess.Popen(["caffeinate", "-di"])
            except OSError:
                _caf_proc = None


def stop_caffeinate() -> None:
    global _caf_count, _caf_proc
    with _caf_lock:
        _caf_count = max(0, _caf_count - 1)
        if _caf_count == 0 and _caf_proc is not None:
            try:
                _caf_proc.terminate()
            except OSError:
                pass
            _caf_proc = None


def _append(path: str, data: bytes) -> None:
    with open(path, "ab") as f:
        f.write(data)


class NewRecording(BaseModel):
    title: str | None = None
    type: str
    course: str | None = None
    lang: str | None = None
    mime: str = "audio/mp4"


class Pin(BaseModel):
    t: float
    label: str = ""


def router(db: DB, worker: Worker) -> APIRouter:
    r = APIRouter(prefix="/api")
    seqs: dict[str, int] = {}
    lock = threading.Lock()  # guards seqs and serializes appends

    def need(job_id: str) -> Job:
        job = db.get(job_id)
        if job is None:
            raise HTTPException(404, "ไม่พบงานนี้")
        return job

    def finalize(job: Job):
        """Stop recording: discard if too short, else queue for transcription."""
        with lock:
            active = seqs.pop(job.id, None) is not None
        if active:
            stop_caffeinate()
        duration = 0.0
        if job.audio_path and os.path.exists(job.audio_path):
            _, duration = core.probe_audio(job.audio_path)
        if not duration or duration < 1:
            if job.audio_path:
                try:
                    os.unlink(job.audio_path)
                except OSError:
                    pass
            db.delete(job.id)
            events.bump()
            return {"discarded": True}
        job = db.update(job.id, status="queued", duration=duration)
        events.bump()
        worker.wake()
        return job_to_dict(job, db)

    def create(body: NewRecording):
        cfg = config.load()
        ext = "webm" if "webm" in body.mime else "m4a"
        title = body.title or "บันทึก " + datetime.now().strftime("%Y-%m-%d %H:%M")
        job = db.create_job(title=title, type=body.type, course=body.course,
                            lang=body.lang or cfg["default_lang"], audio_path=None,
                            status="recording", mime=body.mime)
        try:
            path = storage.allocate(cfg["audio_dir"], job.id, ext)
            path.touch()
            job = db.update(job.id, audio_path=str(path))
        except storage.StorageUnavailable:
            db.delete(job.id)
            return JSONResponse({"detail": "ที่เก็บเสียงไม่พร้อม",
                                 "storage": storage.status(cfg["audio_dir"]).to_dict()}, status_code=409)
        except BaseException:
            db.delete(job.id)
            raise
        with lock:
            seqs[job.id] = 0
        start_caffeinate()
        events.bump()
        return job_to_dict(job, db)

    @r.post("/recordings")
    def create_recording(body: NewRecording):
        return create(body)

    def chunk_sync(job_id: str, seq: int, data: bytes):
        job = need(job_id)
        if job.status != "recording":
            return JSONResponse({"detail": "ไม่ได้กำลังอัดอยู่"}, status_code=409)
        with lock:
            if job_id not in seqs:
                size = os.path.getsize(job.audio_path) if job.audio_path and os.path.exists(job.audio_path) else 0
                if size:
                    return JSONResponse({"expected": None, "detail": "ต้องเริ่มอัดใหม่"}, status_code=409)
                seqs[job_id] = 0
                start_caffeinate()
            expected = seqs[job_id]
            if seq < expected:
                return {"skipped": True}
            if seq > expected:
                return JSONResponse({"expected": expected}, status_code=409)
            try:
                _append(job.audio_path, data)
            except OSError as e:
                if e.errno != errno.ENOSPC:
                    raise
                full = True
            else:
                seqs[job_id] = expected + 1
                full = False
        if full:
            finalize(job)
            return JSONResponse({"detail": "ดิสก์เต็ม — เก็บส่วนที่อัดได้แล้ว"}, status_code=507)
        return {"ok": True, "next": expected + 1}

    @r.post("/recordings/{job_id}/chunk")
    async def chunk(job_id: str, seq: int, request: Request):
        data = await request.body()
        return await run_in_threadpool(chunk_sync, job_id, seq, data)

    @r.post("/recordings/{job_id}/pin")
    def pin(job_id: str, body: Pin):
        need(job_id)
        db.add_pin(job_id, body.t, body.label)
        return {"ok": True}

    @r.post("/recordings/{job_id}/stop")
    def stop(job_id: str):
        job = need(job_id)
        if job.status != "recording":
            raise HTTPException(409, "ไม่ได้กำลังอัดอยู่")
        return finalize(job)

    @r.post("/jobs/{job_id}/resume")
    def resume(job_id: str):
        job = need(job_id)
        if job.status != "interrupted":
            raise HTTPException(409, "งานนี้ไม่ได้ถูกขัดจังหวะ")
        return finalize(job)

    return r
