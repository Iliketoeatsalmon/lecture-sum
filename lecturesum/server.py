"""FastAPI app factory: system routes (status, settings, SSE) + job routes."""
from __future__ import annotations

import asyncio
import json
import threading
import time
from importlib import metadata
from pathlib import Path

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import config, events, health, recording, storage
from .api_jobs import make_router
from .db import DB
from .worker import Worker


def _version() -> str:
    try:
        return metadata.version("lecturesum")
    except Exception:
        return "0.1.0"


def _system_router(db: DB, worker: Worker) -> APIRouter:
    r = APIRouter(prefix="/api")
    move = {"running": False, "done": 0, "total": 0, "error": None}

    def run_move(new_dir: str) -> None:
        try:
            jobs = [j for j in db.list(limit=1_000_000) if storage.is_reachable(j.audio_path)]
            paths = [j.audio_path for j in jobs]
            move["total"] = len(paths)

            def prog(t):
                move["done"], move["total"] = t

            moved = storage.move_all(paths, new_dir, prog)
            for j in jobs:
                if j.audio_path in moved:
                    db.update(j.id, audio_path=moved[j.audio_path])
            events.bump()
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
        new = config.save(patch)
        if (body.get("move_existing") and new["audio_dir"] != old["audio_dir"]
                and not move["running"]):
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
        try:
            return sorted(p.name for p in d.iterdir() if p.is_dir() and not p.name.startswith("."))
        except OSError:
            return []

    @r.get("/events")
    async def sse(request: Request):
        async def gen():
            last = None
            last_send = time.monotonic()
            while True:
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
    app.include_router(make_router(db, worker))
    app.include_router(_system_router(db, worker))
    app.include_router(recording.router(db, worker))
    if web_dir is not None:
        app.mount("/", StaticFiles(directory=str(web_dir), html=True), name="web")
    return app
