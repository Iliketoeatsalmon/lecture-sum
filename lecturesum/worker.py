"""Background job worker: transcribe -> summarize -> write notes."""
from __future__ import annotations

import datetime as dt
import logging
import threading
import time

from . import config, core, events, health, storage
from .catalog import Catalog
from .db import DB, Job
from .pack_worker import process_pack

log = logging.getLogger(__name__)


class Worker:
    def __init__(self, db: DB, *, backend=None, summarize=None, write_notes=None, poll: float = 1.0,
                 catalog=None, run_pack=None, export_pack=None):
        self.db = db
        self.catalog = catalog if catalog is not None else Catalog(db)
        self._run_pack = run_pack
        self._export_pack = export_pack
        self._backend = backend
        self._summarize = summarize
        self._write_notes = write_notes
        self.poll = poll
        self._wake = threading.Event()
        self._pack_wake = threading.Event()
        self._pack_thread: threading.Thread | None = None
        self._stop = False
        self._thread: threading.Thread | None = None

    # --- lifecycle
    def start(self) -> None:
        self.db.recover()
        self.catalog.recover_packs()
        events.bump()
        self._stop = False
        self._thread = threading.Thread(target=self._loop, daemon=True, name="lecturesum-worker")
        self._thread.start()
        self._pack_thread = threading.Thread(target=self._pack_loop, daemon=True, name="lecturesum-packs")
        self._pack_thread.start()

    def stop(self) -> None:
        self._stop = True
        self._wake.set()
        self._pack_wake.set()

    def wake(self) -> None:
        self._wake.set()
        self._pack_wake.set()

    def _loop(self) -> None:
        while not self._stop:
            try:
                job = self.db.next_queued()
            except Exception:
                log.exception("next_queued failed")
                job = None
            if job is not None:
                self.process(job)
                continue
            self._wake.wait(self.poll)
            self._wake.clear()

    def _pack_loop(self) -> None:
        while not self._stop:
            try:
                pack = self.catalog.next_pack()
            except Exception:
                log.exception("next_pack failed")
                pack = None
            if pack is not None:
                try:
                    process_pack(self, pack)
                except Exception:
                    log.exception("process_pack crashed")
                else:
                    continue
            self._pack_wake.wait(self.poll)
            self._pack_wake.clear()

    def retry(self, job_id: str) -> None:
        prev = self.db.get(job_id)
        extra = {} if prev and prev.status == "error" else {"summary_md": None}
        self._set(job_id, status="queued", error=None, progress=0.0, **extra)
        self.wake()

    # --- helpers
    def _set(self, job_id: str, **f) -> Job:
        job = self.db.update(job_id, **f)
        events.bump()
        return job

    def _get_backend(self):
        if self._backend is None:
            from .transcribe import get_backend
            self._backend = get_backend()
        return self._backend

    def _transcribe(self, job: Job, cfg: dict, duration: float) -> tuple[list, str]:
        backend = self._get_backend()
        rate = cfg["whisper_rate"]
        t0 = time.monotonic()
        done = threading.Event()

        def tick():
            while not done.wait(2.0):
                p = min(0.99, (time.monotonic() - t0) / max(1, duration * rate))
                try:
                    self._set(job.id, progress=p)
                except Exception:
                    log.exception("progress update failed")

        ticker = threading.Thread(target=tick, daemon=True)
        ticker.start()
        try:
            lang = None if job.lang == "auto" else job.lang
            result = backend.transcribe(job.audio_path, cfg["whisper_model"], lang)
        finally:
            done.set()
            ticker.join(timeout=1)
        elapsed = time.monotonic() - t0
        if duration > 0:
            try:
                config.save({"whisper_rate": elapsed / duration})
            except Exception:
                log.warning("could not save whisper_rate", exc_info=True)
        return core.clean_segments(result["segments"]), result.get("language") or (lang or "")

    # --- main
    def process(self, job: Job) -> None:
        try:
            self._process(job)
        except Exception as e:
            log.exception("job %s failed", job.id)
            try:
                self._set(job.id, status="error", error=str(e) or e.__class__.__name__)
            except Exception:
                log.exception("could not record error for %s", job.id)

    def _process(self, job: Job) -> None:
        cfg = config.load()
        duration = job.duration
        date = dt.date.today().isoformat()
        if job.audio_path and storage.is_reachable(job.audio_path):
            try:
                date, probed = core.probe_audio(job.audio_path)
                if not duration:
                    duration = probed
                    self._set(job.id, duration=duration)
            except Exception:
                log.warning("probe_audio failed for %s", job.id, exc_info=True)

        segments, language = job.segments, job.language
        if segments is None:
            if not storage.is_reachable(job.audio_path):
                self._set(job.id, status="error", error="ไฟล์เสียงไม่พร้อม (SSD ไม่ได้เสียบ?)")
                return
            self._set(job.id, status="transcribing", progress=0.0, error=None)
            segments, language = self._transcribe(job, cfg, duration)
            self._set(job.id, segments=segments, language=language, progress=1.0)

        self._set(job.id, status="summarizing", error=None)
        summary = job.summary_md
        if not summary:
            text = "\n".join(core.transcript_lines(segments))
            summarize = self._summarize or core.summarize
            try:
                summary = summarize(type_=job.type, title=job.title, course=job.course, date=date,
                                    language=language, transcript_text=text, model=cfg["claude_model"])
            except core.SummaryError as e:
                health.invalidate_claude()
                self._set(job.id, status="error", error=str(e))
                return
            self._set(job.id, summary_md=summary)

        fields = {}
        if cfg.get("vault_path"):
            write_notes = self._write_notes or core.write_notes
            sp, tp = write_notes(vault=cfg["vault_path"], type_=job.type, course=job.course,
                                 title=job.title, date=date, duration=duration, language=language,
                                 audio_path=job.audio_path, segments=segments, summary_md=summary)
            fields = {"note_path": str(sp) if sp else None, "transcript_note_path": str(tp)}
        self._set(job.id, status="done", progress=1.0, error=None, **fields)
