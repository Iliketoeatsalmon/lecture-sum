"""Run filesystem calls that may block on a macOS folder-permission (TCC) prompt without hanging a request.

With a `key`, calls are single-flight: while a call for that key is still blocked, new callers get
"pending" immediately (no new thread). A result that arrives after its caller gave up is cached for
CACHE_S so the next request sees it instantly.
"""
import threading
import time

CACHE_S = 2.0
_lock = threading.Lock()
_inflight: dict = {}  # key -> {"abandoned": bool}
_cache: dict = {}  # key -> (expires_at, (ok, result))


def timed_out(fn, timeout: float = 3.0, key=None):
    """-> (ok, result, pending). pending is True when the call is (still) blocked."""
    state = {"abandoned": False}
    box: list = []
    done = threading.Event()
    if key is not None:
        with _lock:
            hit = _cache.get(key)
            if hit and hit[0] > time.monotonic():
                return (*hit[1], False)
            if key in _inflight:
                return False, None, True
            _inflight[key] = state

    def work():
        try:
            res = (True, fn())
        except Exception:
            res = (False, None)
        box.append(res)
        if key is not None:
            with _lock:
                _inflight.pop(key, None)
                if state["abandoned"]:
                    _cache[key] = (time.monotonic() + CACHE_S, res)
        done.set()

    threading.Thread(target=work, daemon=True, name="fs-guard").start()
    if done.wait(timeout):
        return (*box[0], False)
    with _lock:
        state["abandoned"] = True
        if box and key is not None:  # finished in the gap
            _cache[key] = (time.monotonic() + CACHE_S, box[0])
    return False, None, True


def run(fn, timeout: float = 3.0, key=None):
    """-> (ok, result); timeout or error gives (False, None)."""
    ok, res, _ = timed_out(fn, timeout, key)
    return ok, res
