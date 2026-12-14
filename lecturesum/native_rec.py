"""Native in-app recording: ffmpeg (avfoundation) spawned by the server, with live level + pins."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import config, events, peaks, recording, storage
from .api_jobs import check_lang, check_type, job_to_dict

EARLY_S = 3.0
STOP_WAIT = 10.0
SILENCE_DB = -80.0
SILENCE_S = 10.0
PERM_MSG = ("ไม่ได้รับสิทธิ์ไมโครโฟน — เปิด System Settings › Privacy & Security › Microphone "
            "แล้วเปิดสิทธิ์ให้ Lecture Sum")
SILENT_MSG = "ไม่ได้ยินเสียงจากไมค์ — ตรวจว่าเลือกไมค์ถูกตัวในตั้งค่า"
_PERM_WORDS = ("not authorized", "operation not permitted", "input/output error", "could not")
_RMS = re.compile(r"lavfi\.astats\.Overall\.RMS_level=(-?inf|-?[\d.]+)", re.I)
_DEV = re.compile(r"\]\s+\[(\d+)\]\s+(.+?)\s*$")
_current: "NativeRecorder | None" = None


def available() -> bool:
    return sys.platform == "darwin" and bool(
        shutil.which("ffmpeg") or os.path.exists("/opt/homebrew/bin/ffmpeg"))


def parse_db(line: str) -> float | None:
    m = _RMS.search(line)
    if not m:
        return None
    return -120.0 if "inf" in m.group(1).lower() else float(m.group(1))


def db_to_level(db: float) -> float:
    return max(0.0, min(1.0, (db + 60.0) / 60.0))


def parse_devices(text: str) -> list[dict]:
    out, in_audio = [], False
    for line in text.splitlines():
        if "AVFoundation audio devices" in line:
            in_audio = True
        elif "AVFoundation video devices" in line:
            in_audio = False
        elif in_audio and (m := _DEV.search(line)):
            out.append({"index": m.group(1), "name": m.group(2)})
    return out


def list_devices() -> list[dict]:
    try:
        r = subprocess.run([peaks._ffmpeg(), "-hide_banner", "-f", "avfoundation", "-list_devices", "true",
                            "-i", ""], capture_output=True, timeout=15)
        text = (r.stderr or b"").decode(errors="replace")
    except (OSError, subprocess.SubprocessError):
        text = ""
    return [{"index": "default", "name": "ค่าเริ่มต้นของระบบ"}] + parse_devices(text)


def build_cmd(device: str, path: str) -> list[str]:
    af = ("asetnsamples=n=4800,astats=metadata=1:reset=1,"
          "ametadata=mode=print:key=lavfi.astats.Overall.RMS_level:file=-")
    return [peaks._ffmpeg(), "-hide_banner", "-nostats", "-loglevel", "error", "-f", "avfoundation",
            "-i", f":{device or 'default'}", "-ac", "1", "-ar", "48000", "-c:a", "aac", "-b:a", "96k",
            "-af", af, "-f", "mp4", "-movflags", "+frag_keyframe+empty_moov+default_base_moof", path]


class NativeStart(BaseModel):
    title: str | None = None
    type: str
    course: str | None = None
    lang: str | None = None
    use_local: int = 0


class NativePin(BaseModel):
    label: str | None = None


class NativeRecorder:
    def __init__(self, db, worker, finalize):
        self.db, self.worker, self.finalize = db, worker, finalize
        self.lock = threading.RLock()
        self._reset()

    def _reset(self):
        self.state, self.proc, self.job, self.error = "idle", None, None, None
        self.permission, self.warning = False, None
        self.level, self.spawned, self.t0, self.stderr = 0.0, 0.0, None, ""
        self.silent_since_ok = False
        self.done = threading.Event()
        self.thread = None

    def _elapsed(self) -> float:
        return max(0.0, time.monotonic() - self.t0) if self.t0 else 0.0

    def status(self) -> dict:
        with self.lock:
            return {"available": available(), "state": self.state,
                    "job_id": self.job.id if self.job else None, "elapsed": self._elapsed(),
                    "level": self.level, "error": self.error, "permission": self.permission,
                    "warning": self.warning}

    def start(self, body: NativeStart):
        check_type(body.type)
        check_lang(body.lang)
        with self.lock:
            if self.state in ("starting", "recording", "stopping"):
                raise HTTPException(409, "กำลังอัดอยู่แล้ว")
            cfg = config.load()
            audio_dir = config.DEFAULTS["audio_dir"] if body.use_local else cfg["audio_dir"]
            title = body.title or "บันทึก " + datetime.now().strftime("%Y-%m-%d %H:%M")
            job = self.db.create_job(title=title, type=body.type, course=body.course,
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
            except BaseException:
                self.db.delete(job.id)
                raise
            self._reset()
            self.job = job
            try:
                self._spawn(cfg.get("input_device") or "default")
            except OSError as e:
                self.db.delete(job.id)
                self.state, self.job, self.error = "error", None, f"เริ่มอัดไม่สำเร็จ: {e}"
                raise HTTPException(500, self.error)
            self.state = "starting"
            recording.start_caffeinate()
            events.bump()
            return job_to_dict(job, self.db)

    def _spawn(self, device: str):
        proc = subprocess.Popen(build_cmd(device, self.job.audio_path), stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.proc, self.spawned = proc, time.monotonic()
        self.done = threading.Event()
        self.thread = threading.Thread(target=self._run, args=(proc, self.done), daemon=True,
                                       name="native-rec")
        self.thread.start()

    def _read_err(self, proc):
        try:
            for line in proc.stderr:
                with self.lock:
                    self.stderr = (self.stderr + line)[-4000:]
        except (OSError, ValueError):
            pass

    def _run(self, proc, done):
        threading.Thread(target=self._read_err, args=(proc,), daemon=True).start()
        try:
            for line in proc.stdout:
                db = parse_db(line)
                if db is None:
                    continue
                with self.lock:
                    if proc is not self.proc:
                        return
                    now = time.monotonic()
                    if self.t0 is None:
                        self.t0 = now
                        if self.state == "starting":
                            self.state = "recording"
                            events.bump()
                    self.level = db_to_level(db)
                    if db > SILENCE_DB:
                        self.silent_since_ok = True
                        self.warning = None
                    elif not self.silent_since_ok and now - self.t0 >= SILENCE_S:
                        self.warning = SILENT_MSG
        except (OSError, ValueError):
            pass
        try:
            proc.wait()
        except Exception:
            pass
        with self.lock:
            if proc is not self.proc:
                done.set()
                return
            if self.state == "stopping":
                done.set()
                return
            early = self.t0 is None or time.monotonic() - self.spawned < EARLY_S
            job, self.job = self.job, None
            self.level = 0.0
            self.t0 = None
        recording.stop_caffeinate()
        if early:
            self._drop(job)
            with self.lock:
                self.state, self.permission, self.error = "error", True, PERM_MSG
        else:
            try:
                self.finalize(job)
            except Exception:
                pass
            with self.lock:
                self.state, self.permission = "error", False
                self.error = "การอัดหยุดกะทันหัน — เก็บส่วนที่อัดได้แล้ว"
        events.bump()
        done.set()

    def _drop(self, job):
        try:
            if job.audio_path:
                os.unlink(job.audio_path)
        except OSError:
            pass
        self.db.delete(job.id)

    def pin(self, label: str = ""):
        with self.lock:
            if self.state != "recording" or not self.job:
                raise HTTPException(409, "ไม่ได้กำลังอัดอยู่")
            self.db.add_pin(self.job.id, self._elapsed(), label or "")
        return {"ok": True}

    def stop(self):
        with self.lock:
            if self.state not in ("starting", "recording"):
                raise HTTPException(409, "ไม่ได้กำลังอัดอยู่")
            graceful = self.state == "recording"
            self.state = "stopping"
            proc, done, job = self.proc, self.done, self.job
        try:
            if graceful:
                try:
                    proc.stdin.write("q\n")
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
        res = self.finalize(job)
        return res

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


def router(db, worker, finalize) -> APIRouter:
    global _current
    rec = _current = NativeRecorder(db, worker, finalize)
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
