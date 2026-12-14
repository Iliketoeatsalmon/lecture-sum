"""Run filesystem calls that may block on a macOS folder-permission (TCC) prompt without hanging a request.

With a `key`, calls are single-flight: while a call for that key is running, new callers wait on it (up to their
own timeout) instead of spawning another thread; still blocked at the deadline = pending. A result that arrives after its caller gave up is cached for
CACHE_S so the next request sees it instantly.
"""
import threading
import time

CACHE_S = 2.0
_lock = threading.Lock()
_inflight: dict = {}  # key -> {"abandoned": bool}
_cache: dict = {}  # key -> (expires_at, (ok, result))


def timed_out(fn, timeout: float = 3.0, key=None):
    """-> (ok, result, pending). pending is True when the call is still blocked at the deadline."""
    deadline = time.monotonic() + timeout
    state = {"abandoned": False, "done": threading.Event(), "res": None}
    if key is not None:
        with _lock:
            hit = _cache.get(key)
            if hit and hit[0] > time.monotonic():
                return (*hit[1], False)
            cur = _inflight.get(key)
            if cur is None:
                _inflight[key] = state
            else:
                state, fn = cur, None  # join the call already running
    if fn is not None:
        def work():
            try:
                res = (True, fn())
            except Exception:
                res = (False, None)
            with _lock:
                state["res"] = res
                if key is not None:
                    _inflight.pop(key, None)
                    if state["abandoned"]:
                        _cache[key] = (time.monotonic() + CACHE_S, res)
            state["done"].set()

        threading.Thread(target=work, daemon=True, name="fs-guard").start()
    if state["done"].wait(max(0.0, deadline - time.monotonic())):
        return (*state["res"], False)
    with _lock:
        state["abandoned"] = True
        res = state["res"]
        if res is not None and key is not None:  # finished in the gap: cache it ourselves
            _cache[key] = (time.monotonic() + CACHE_S, res)
    return (*res, False) if res is not None else (False, None, True)


def run(fn, timeout: float = 3.0, key=None):
    """-> (ok, result); timeout or error gives (False, None)."""
    ok, res, _ = timed_out(fn, timeout, key)
    return ok, res
