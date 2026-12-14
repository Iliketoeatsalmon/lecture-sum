"""Health checks: claude CLI and whisper model availability."""
from __future__ import annotations

import shutil
import subprocess
import threading
import time

from .transcribe import get_backend

_claude_cache: tuple[float, dict] | None = None
_lock = threading.Lock()
_models: dict[str, dict] = {}


_checking = False
_last_thread: threading.Thread | None = None


def _run_check() -> dict:
    if shutil.which("claude") is None:
        return {"installed": False, "ok": False, "detail": "ไม่พบคำสั่ง claude"}
    try:
        r = subprocess.run(
            ["claude", "-p", "--model", "haiku", "--tools", "", "--no-session-persistence",
             "reply with: ok"],
            capture_output=True, text=True, timeout=90)
        ok = r.returncode == 0 and bool((r.stdout or "").strip())
        detail = "ok" if ok else ((r.stderr or r.stdout or "").strip()[:300] or f"exit {r.returncode}")
        return {"installed": True, "ok": ok, "detail": detail}
    except subprocess.TimeoutExpired:
        return {"installed": True, "ok": False, "detail": "claude ตอบช้าเกิน 90 วินาที"}
    except Exception as e:
        return {"installed": True, "ok": False, "detail": str(e)}


def _bg() -> None:
    global _claude_cache, _checking
    try:
        res = _run_check()
    except Exception as e:
        res = {"installed": True, "ok": False, "detail": str(e)}
    with _lock:
        _claude_cache = (time.monotonic(), res)
        _checking = False
    try:
        from . import events
        events.bump()
    except Exception:
        pass


def claude_status(refresh: bool = False) -> dict:
    """Never blocks: cached result if fresh, else 'checking' + one background check."""
    global _checking, _last_thread
    with _lock:
        if not refresh and _claude_cache:
            return _claude_cache[1]
        installed = shutil.which("claude") is not None
        if not _checking:
            _checking = True
            _last_thread = threading.Thread(target=_bg, daemon=True)
            _last_thread.start()
    return {"installed": installed, "ok": None, "state": "checking", "detail": ""}


def invalidate_claude() -> None:
    """Drop the cached claude status (called when a summary fails)."""
    global _claude_cache
    with _lock:
        _claude_cache = None


def wait_for_check(timeout: float = 5.0) -> None:
    """Test hook: join the background check thread."""
    t = _last_thread
    if t:
        t.join(timeout)


def model_status(model: str) -> dict:
    with _lock:
        st = dict(_models.get(model, {}))
    downloading = bool(st.get("downloading"))
    ready = False
    if not downloading:
        try:
            ready = bool(get_backend().model_ready(model))
        except Exception:
            ready = False
    return {"ready": ready, "downloading": downloading, "error": st.get("error")}


def start_model_download(model: str) -> None:
    with _lock:
        if _models.get(model, {}).get("downloading"):
            return
        _models[model] = {"downloading": True, "error": None}

    def run():
        err = None
        try:
            get_backend().download(model)
        except Exception as e:
            err = str(e) or e.__class__.__name__
        with _lock:
            _models[model] = {"downloading": False, "error": err}

    threading.Thread(target=run, daemon=True).start()
