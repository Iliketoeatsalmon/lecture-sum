"""FastAPI app factory: system routes (status, settings, SSE) + job routes."""
from __future__ import annotations

import asyncio
import json
import re
import threading
import time
from importlib import metadata
from pathlib import Path

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import config, paths, events, fs_guard, health, native_rec, recording, storage
from .api_courses import make_router as courses_router
from .api_docs import make_router as docs_router
from .api_jobs import make_router
from .api_sync_control import make_router as sync_control_router
from .catalog import Catalog
from .db import DB
from .sync import schema as sync_schema
from .sync.auth import Auth
from .sync.server import SyncServer
from .worker import Worker


def _version() -> str:
    try:
        return metadata.version("lecturesum")
    except Exception:
        return "0.1.0"


_ORIGIN_OK = re.compile(r"^http://(127\.0\.0\.1|localhost)(:\d+)?$")


def _system_router(db: DB, worker: Worker) -> APIRouter:
    r = APIRouter(prefix="/api")
    move = {"running": False, "done": 0, "total": 0, "error": None}

    def run_move(new_dir: str) -> None:
        try:
            jobs = [j for j in db.list(limit=1_000_000) if storage.is_reachable(j.audio_path)]
            paths = [j.audio_path for j in jobs]
            by_path = {j.audio_path: j.id for j in jobs}
            move["total"] = len(paths)

            def prog(t):
                move["done"], move["total"] = t

            def moved_one(old, new):  # persist each file as soon as it moves
                db.update(by_path[old], audio_path=new)
                events.bump()

            storage.move_all(paths, new_dir, prog, moved_one)
        except Exception as e:
            move["error"] = str(e) or e.__class__.__name__
        finally:
            move["running"] = False
            events.bump()

    @r.get("/status")
    def status():
        cfg = config.load()
        return {"version": _version(), "claude": health.claude_status(),
                "model": health.model_status(cfg["whisper_model"]),
                "storage": storage.status(cfg["audio_dir"]).to_dict(),
                "native_available": native_rec.available(),
                "settings_onboarded": bool(cfg.get("onboarded")),
                "move": dict(move)}

    @r.post("/model/download")
    def model_download():
        health.start_model_download(config.load()["whisper_model"])
        return {"ok": True}

    @r.post("/claude/check")
    def claude_check():
        return health.claude_status(refresh=True)

    @r.get("/settings")
    def get_settings():
        return config.load()

    @r.put("/settings")
    def put_settings(body: dict):
        old = config.load()
        patch = {k: v for k, v in body.items() if k in config.DEFAULTS}
        if "audio_dir" in patch:
            ad = patch["audio_dir"]
            if not isinstance(ad, str) or not ad.strip() or not Path(ad).expanduser().is_absolute():
                raise HTTPException(422, "ที่เก็บเสียงต้องเป็นพาธเต็ม (ขึ้นต้นด้วย /)")
        if patch.get("vault_path"):
            vp = patch["vault_path"]
            if not isinstance(vp, str):
                raise HTTPException(422, "ไม่พบโฟลเดอร์ Vault")
            ok, isdir, pending = fs_guard.timed_out(lambda: Path(vp).expanduser().is_dir(), key=("vault_isdir", vp))
            if not pending and not isdir:  # pending = macOS permission prompt: accept the path
                raise HTTPException(422, "ไม่พบโฟลเดอร์ Vault")
        will_move = bool(body.get("move_existing") and patch.get("audio_dir")
                         and patch["audio_dir"] != old["audio_dir"])
        if will_move and db.any_recording():
            raise HTTPException(409, "กำลังอัดเสียงอยู่ — ย้ายไฟล์ไม่ได้ตอนนี้")
        new = config.save(patch)
        if will_move and not move["running"]:
            move.update(running=True, done=0, total=0, error=None)
            threading.Thread(target=run_move, args=(new["audio_dir"],), daemon=True).start()
        events.bump()
        return new

    @r.get("/courses/suggest")
    def suggest():
        cfg = config.load()
        if not cfg.get("vault_path"):
            return []
        d = Path(cfg["vault_path"]).expanduser() / cfg["folders"]["lecture"]
        ok, names, pending = fs_guard.timed_out(
            lambda: sorted(p.name for p in d.iterdir() if p.is_dir() and not p.name.startswith(".")),
            key=("suggest", str(d)))
        return JSONResponse(names if ok else [], headers={"X-Vault-Pending": "1"} if pending else None)

    @r.get("/events")
    async def sse(request: Request):
        async def gen():
            last = None
            last_send = time.monotonic()
            while not events.closing.is_set():
                if await request.is_disconnected():
                    return
                st = await asyncio.to_thread(
                    lambda: storage.status(config.load()["audio_dir"]).to_dict())
                cur = (events.version(), st["available"])
                if cur != last:
                    last = cur
                    last_send = time.monotonic()
                    yield f"data: {json.dumps({'v': cur[0], 'storage': st}, ensure_ascii=False)}\n\n"
                elif time.monotonic() - last_send >= 15:
                    last_send = time.monotonic()
                    yield ": ping\n\n"
                await asyncio.sleep(0.5)
        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache"})

    return r


def create_app(db: DB, worker: Worker, *, web_dir: Path | None = None) -> FastAPI:
    app = FastAPI(title="lecture-sum")
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @app.middleware("http")
    async def reject_foreign_origin(request: Request, call_next):
        origin = request.headers.get("origin")
        if (request.method not in ("GET", "HEAD", "OPTIONS") and origin is not None
                and not _ORIGIN_OK.match(origin)):
            return JSONResponse({"detail": "origin ไม่ได้รับอนุญาต"}, status_code=403)
        return await call_next(request)

    catalog = Catalog(db)
    worker.catalog = catalog
    catalog.migrate(config.load().get("courses") or [])
    sync_schema.install(db)
    catalog.sweep_orphans(paths.home() / "documents")
    app.state.sync = SyncServer(db, catalog, worker, Auth(db), config.load)
    app.include_router(sync_control_router(app.state.sync))
    app.include_router(make_router(db, worker, catalog))
    app.include_router(_system_router(db, worker))  # before courses router: /courses/suggest
    app.include_router(courses_router(db, catalog))
    app.include_router(docs_router(catalog, worker))
    rec = recording.router(db, worker, catalog=catalog)
    app.include_router(rec)
    app.include_router(native_rec.router(db, worker, rec.finalize, catalog))

    def _watch() -> None:
        while not events.closing.wait(10):
            try:
                rec.watchdog()
            except Exception:
                pass

    threading.Thread(target=_watch, daemon=True, name="recording-watchdog").start()
    if web_dir is not None:
        app.mount("/", StaticFiles(directory=str(web_dir), html=True), name="web")
    return app
