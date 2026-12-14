"""Recording API: chunked upload while recording, keep-awake via caffeinate."""
from __future__ import annotations

import errno
import os
import subprocess
import threading
import time
from pathlib import Path
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import config, core, events, peaks, storage
from .api_jobs import check_lang, check_type, job_to_dict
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
                _caf_proc = subprocess.Popen(["caffeinate", "-di", "-w", str(os.getpid())])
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


def shutdown() -> None:
    """Kill caffeinate and reset the refcount (app exit)."""
    global _caf_count, _caf_proc
    with _caf_lock:
        _caf_count = 0
        if _caf_proc is not None:
            try:
                _caf_proc.terminate()
            except OSError:
                pass
            _caf_proc = None


STALE_AFTER = 60.0


def _remux(path: str) -> float:
    """Rewrite container headers (streamed WebM / fragmented mp4 lack a duration). Returns new duration or 0."""
    src = Path(path)
    tmp = src.with_name(src.stem + ".remux" + src.suffix)
    cmd = [peaks._ffmpeg(), "-v", "error", "-y", "-i", str(src), "-c", "copy"]
    if src.suffix.lower() in (".m4a", ".mp4"):
        cmd += ["-movflags", "+faststart"]
    cmd.append(str(tmp))
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=1800)
        if r.returncode != 0 or not tmp.exists():
            return 0.0
        _, dur = core.probe_audio(str(tmp))
        if dur and dur > 0:
            os.replace(tmp, src)
            return dur
        return 0.0
    except (OSError, subprocess.SubprocessError):
        return 0.0
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def _append(path: str, data: bytes) -> None:
    with open(path, "ab") as f:
        f.write(data)


class NewRecording(BaseModel):
    title: str | None = None
    type: str
    course: str | None = None
    course_id: str | None = None
    lang: str | None = None
    mime: str = "audio/mp4"
    use_local: int = 0


class Pin(BaseModel):
    t: float
    label: str | None = None


def router(db: DB, worker: Worker, clock=time.monotonic, catalog=None) -> APIRouter:
    from .api_courses import resolve_course
    from .catalog import Catalog
    catalog = catalog or Catalog(db)
    r = APIRouter(prefix="/api")
    seqs: dict[str, int] = {}
    last_chunk: dict[str, float] = {}
    lock = threading.Lock()  # guards seqs and serializes appends

    def need(job_id: str) -> Job:
        job = db.get(job_id)
        if job is None:
            raise HTTPException(404, "ไม่พบงานนี้")
        return job

    def finalize(job: Job):
        """Stop recording: discard only if nothing was recorded, else queue for transcription."""
        with lock:
            active = seqs.pop(job.id, None) is not None
            last_chunk.pop(job.id, None)
        if active:
            stop_caffeinate()
        path = job.audio_path
        exists = bool(path) and os.path.exists(path)
        if not exists and not (path and os.path.isdir(os.path.dirname(path))):
            # storage unplugged: never discard — keep the job so it can be resumed later
            db.update(job.id, status="interrupted")
            events.bump()
            audio_dir = config.load()["audio_dir"]
            return JSONResponse({"detail": "ที่เก็บเสียงไม่พร้อม",
                                 "storage": storage.status(audio_dir).to_dict()}, status_code=409)
        size = os.path.getsize(path) if exists else 0
        if size == 0:
            if path:
                try:
                    os.unlink(path)
                except OSError:
                    pass
            db.delete(job.id)
            events.bump()
            return {"discarded": True}
        _, duration = core.probe_audio(path)
        if not duration:
            duration = _remux(path)  # worker re-probes if still 0
        job = db.update(job.id, status="queued", duration=duration or 0.0)
        events.bump()
        worker.wake()
        return job_to_dict(job, db)

    def watchdog(now: float | None = None) -> None:
        """Mark recordings with no chunk for STALE_AFTER seconds as interrupted."""
        now = clock() if now is None else now
        stale = []
        with lock:
            for jid in list(seqs):
                if now - last_chunk.get(jid, now) > STALE_AFTER:
                    seqs.pop(jid, None)
                    last_chunk.pop(jid, None)
                    stale.append(jid)
        for jid in stale:
            stop_caffeinate()
            try:
                db.update(jid, status="interrupted")
            except KeyError:
                pass
        if stale:
            events.bump()

    r.watchdog = watchdog
    r.finalize = finalize

    def create(body: NewRecording):
        check_type(body.type)
        check_lang(body.lang)
        cid, cname = resolve_course(catalog, body.course_id, body.course)
        cfg = config.load()
        audio_dir = config.DEFAULTS["audio_dir"] if body.use_local else cfg["audio_dir"]
        ext = "webm" if "webm" in body.mime else "m4a"
        title = body.title or "บันทึก " + datetime.now().strftime("%Y-%m-%d %H:%M")
        job = db.create_job(title=title, type=body.type, course=cname, course_id=cid,
                            lang=body.lang or cfg["default_lang"], audio_path=None,
                            status="recording", mime=body.mime)
        try:
            path = storage.allocate(audio_dir, job.id, ext)
            path.touch()
            job = db.update(job.id, audio_path=str(path))
        except storage.StorageUnavailable:
            db.delete(job.id)
            return JSONResponse({"detail": "ที่เก็บเสียงไม่พร้อม",
                                 "storage": storage.status(audio_dir).to_dict()}, status_code=409)
        except BaseException:
            db.delete(job.id)
            raise
        with lock:
            seqs[job.id] = 0
            last_chunk[job.id] = clock()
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
                return JSONResponse({"expected": None, "detail": "ต้องเริ่มอัดใหม่"}, status_code=409)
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
                last_chunk[job_id] = clock()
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
        db.add_pin(job_id, body.t, body.label or "")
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
