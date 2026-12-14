"""Native in-app recording: ffmpeg (avfoundation) spawned by the server, with live level + pins.

ffmpeg writes fragmented mp4 to disk and streams low-rate mono PCM to stdout; the PCM
drives the level meter, the "first audio" signal and the silence / stall guards.
"""
from __future__ import annotations

import atexit
import logging
import os
import subprocess
import threading
import time
from datetime import datetime

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import config, events, recording, storage
from .api_jobs import check_lang, check_type, job_to_dict
from .native_audio import (  # noqa: F401 (re-exported)
    HEADER_MAX, PERM_MSG, SILENCE_DB, SILENCE_S, SILENT_MSG, STALL_MSG, STALL_S, STOP_WAIT,
    _pid_file, available, build_cmd, classify_exit, db_to_level, kill_orphan, list_devices,
    parse_devices, pcm_db)

log = logging.getLogger("lecturesum.native_rec")
_current: "NativeRecorder | None" = None


class NativeStart(BaseModel):
    title: str | None = None
    type: str
    course: str | None = None
    course_id: str | None = None
    lang: str | None = None
    use_local: int = 0


class NativePin(BaseModel):
    label: str | None = None


class NativeRecorder:
    def __init__(self, db, worker, finalize, clock=time.monotonic, catalog=None):
        from .catalog import Catalog
        self.db, self.worker, self.finalize, self.clock = db, worker, finalize, clock
        self.catalog = catalog or Catalog(db)
        self.lock = threading.RLock()
        self._busy = False
        self._reset()
        kill_orphan()

    def _reset(self):
        self.state, self.proc, self.job, self.error = "idle", None, None, None
        self.permission, self.warning = False, None
        self.level, self.spawned, self.t0, self.last_pcm = 0.0, 0.0, None, 0.0
        self.stderr, self.heard, self.stalled = "", False, False
        self.carry = b""
        self.done = threading.Event()

    def _elapsed(self) -> float:
        return max(0.0, self.clock() - self.t0) if self.t0 is not None else 0.0

    def status(self) -> dict:
        with self.lock:
            warning = self.warning
            if self.state == "recording" and self.clock() - self.last_pcm > STALL_S:
                if not self.stalled:
                    self.stalled = True
                    log.warning("no PCM from ffmpeg for %.0fs", STALL_S)
                warning = STALL_MSG
            else:
                self.stalled = False
            return {"available": available(), "state": self.state,
                    "job_id": self.job.id if self.job else None, "elapsed": self._elapsed(),
                    "level": self.level, "error": self.error, "permission": self.permission,
                    "warning": warning}

    def start(self, body: NativeStart):
        check_type(body.type)
        check_lang(body.lang)
        from .api_courses import resolve_course
        cid, cname = resolve_course(self.catalog, body.course_id, body.course)
        with self.lock:
            if self._busy or self.state in ("starting", "recording", "stopping"):
                raise HTTPException(409, "กำลังอัดอยู่แล้ว")
            self._busy = True
        job = None
        try:
            cfg = config.load()
            audio_dir = config.DEFAULTS["audio_dir"] if body.use_local else cfg["audio_dir"]
            title = body.title or "บันทึก " + datetime.now().strftime("%Y-%m-%d %H:%M")
            job = self.db.create_job(title=title, type=body.type, course=cname, course_id=cid,
                                     lang=body.lang or cfg["default_lang"], audio_path=None,
                                     status="recording", mime="audio/mp4")
            try:
                path = storage.allocate(audio_dir, job.id, "m4a")
                path.touch()
                job = self.db.update(job.id, audio_path=str(path))
            except storage.StorageUnavailable:
                self.db.delete(job.id)
                return JSONResponse({"detail": "ที่เก็บเสียงไม่พร้อม",
                                     "storage": storage.status(audio_dir).to_dict()}, status_code=409)
            with self.lock:
                self._reset()
                self.job = job
                try:
                    self._spawn(cfg.get("input_device") or "default")
                    spawn_err = None
                except OSError as e:
                    self.job, spawn_err = None, e
                if spawn_err is None:
                    self.state = "starting"
            if spawn_err is not None:
                self._drop(job)
                raise HTTPException(500, f"เริ่มอัดไม่สำเร็จ: {spawn_err}")
            recording.start_caffeinate()
            events.bump()
            return job_to_dict(job, self.db)
        except BaseException:
            if job is not None and self.state == "idle" and self.db.get(job.id) is not None \
                    and self.job is None:
                self._drop(job)
            raise
        finally:
            with self.lock:
                self._busy = False

    def _spawn(self, device: str):
        proc = subprocess.Popen(build_cmd(device, self.job.audio_path), stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
        self.proc, self.spawned = proc, self.clock()
        self.done = threading.Event()
        try:
            _pid_file().write_text(str(getattr(proc, "pid", "")))
        except OSError:
            pass
        threading.Thread(target=self._run, args=(proc, self.done), daemon=True, name="native-rec").start()

    def _read_err(self, proc):
        try:
            while True:
                data = proc.stderr.read(512)
                if not data:
                    return
                with self.lock:
                    self.stderr = (self.stderr + data.decode(errors="replace"))[-4000:]
        except Exception:
            pass

    def _feed(self, proc, data: bytes):
        data = self.carry + data
        self.carry = data[-1:] if len(data) % 2 else b""
        db = pcm_db(data)
        if db is None:
            return
        with self.lock:
            if proc is not self.proc:
                return  # replaced/stopped: just keep draining
            now = self.clock()
            self.last_pcm = now
            if self.t0 is None:
                self.t0 = now
                if self.state == "starting":
                    self.state = "recording"
                    events.bump()
            self.level = db_to_level(db)
            if db > SILENCE_DB:
                self.heard, self.warning = True, None
            elif not self.heard and now - self.t0 >= SILENCE_S:
                self.warning = SILENT_MSG

    def _run(self, proc, done):
        errt = threading.Thread(target=self._read_err, args=(proc,), daemon=True)
        errt.start()
        fails = 0
        while True:  # drain stdout until EOF no matter what
            try:
                data = proc.stdout.read(1600)
            except Exception:
                log.exception("ffmpeg stdout read failed")
                fails += 1
                if fails >= 5:  # never stop reading while ffmpeg is alive (pipe would fill and block it)
                    if proc.poll() is not None:
                        break
                    time.sleep(0.05)
                continue
            fails = 0
            if not data:
                break
            try:
                self._feed(proc, data)
            except Exception:
                log.exception("PCM processing failed")
        try:
            proc.wait()
        except Exception:
            pass
        errt.join(2)
        try:
            self._exited(proc)
        except Exception:
            log.exception("ffmpeg exit handler failed")
        finally:
            done.set()

    def _exited(self, proc):
        with self.lock:
            if proc is not self.proc or self.state not in ("starting", "recording"):
                return  # stop() owns the job
            self.state = "stopping"  # claim it so stop() cannot race us
            job, had_pcm, err = self.job, self.t0 is not None, self.stderr
            self.level, self.t0 = 0.0, None
        recording.stop_caffeinate()
        perm, msg = classify_exit(err, had_pcm)
        path = job.audio_path
        size = os.path.getsize(path) if path and os.path.exists(path) else 0
        if not had_pcm and size <= HEADER_MAX:
            self._drop(job)
            error, perm = msg, perm
        else:
            perm = False
            try:
                res = self.finalize(job)
            except Exception:
                log.exception("finalize after ffmpeg exit failed")
                res = None
            kept = self.db.get(job.id) is not None
            error = ("การอัดหยุดกะทันหัน — เก็บส่วนที่อัดได้แล้ว" if kept and not
                     (isinstance(res, dict) and res.get("discarded")) else "การอัดหยุดกะทันหัน")
        with self.lock:
            self.state, self.job, self.permission, self.error = "error", None, perm, error
        events.bump()

    def _drop(self, job):
        try:
            if job.audio_path:
                os.unlink(job.audio_path)
        except OSError:
            pass
        try:
            self.db.delete(job.id)
        except Exception:
            pass

    def pin(self, label: str = ""):
        with self.lock:
            if self.state != "recording" or not self.job:
                raise HTTPException(409, "ไม่ได้กำลังอัดอยู่")
            job_id, t = self.job.id, self._elapsed()
        self.db.add_pin(job_id, t, label or "")
        return {"ok": True}

    def stop(self):
        with self.lock:
            if self.state not in ("starting", "recording"):
                raise HTTPException(409, "ไม่ได้กำลังอัดอยู่")
            graceful = self.state == "recording"
            self.state = "stopping"
            proc, done, job, had_pcm = self.proc, self.done, self.job, self.t0 is not None
        try:
            if graceful:
                try:
                    proc.stdin.write(b"q\n")
                    proc.stdin.flush()
                    proc.stdin.close()
                except (OSError, ValueError):
                    pass
                done.wait(STOP_WAIT)
            if not done.is_set():
                proc.terminate()
                if not done.wait(3):
                    proc.kill()
                    done.wait(3)
        finally:
            recording.stop_caffeinate()
            with self.lock:
                self.state, self.job, self.proc, self.level, self.t0 = "idle", None, None, 0.0, None
            try:
                _pid_file().unlink()
            except OSError:
                pass
        if job is None:
            return {"discarded": True}
        path = job.audio_path
        size = os.path.getsize(path) if path and os.path.exists(path) else 0
        if not had_pcm and size <= HEADER_MAX:  # cancel before any audio: never queue a header-only job
            self._drop(job)
            events.bump()
            return {"discarded": True}
        try:
            return self.finalize(job)
        except Exception as e:
            log.exception("finalize failed")
            try:
                self.db.update(job.id, status="interrupted")
            except Exception:
                pass
            events.bump()
            return JSONResponse({"detail": f"เก็บไฟล์เสียงไม่สำเร็จ: {e}"}, status_code=409)

    def shutdown(self):
        with self.lock:
            active = self.state in ("starting", "recording")
        if active:
            try:
                self.stop()
            except Exception:
                pass


def shutdown() -> None:
    if _current is not None:
        _current.shutdown()


atexit.register(shutdown)


def router(db, worker, finalize, catalog=None) -> APIRouter:
    global _current
    rec = _current = NativeRecorder(db, worker, finalize, catalog=catalog)
    r = APIRouter(prefix="/api/native")

    @r.get("/status")
    def status():
        return rec.status()

    @r.post("/start")
    def start(body: NativeStart):
        return rec.start(body)

    @r.post("/stop")
    def stop():
        res = rec.stop()
        events.bump()
        return res

    @r.post("/pin")
    def pin(body: NativePin | None = None):
        return rec.pin(body.label if body else "")

    @r.get("/devices")
    def devices():
        return list_devices()

    return r
