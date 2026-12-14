import threading

_lock = threading.Lock()
_v = 0


def bump() -> None:
    global _v
    with _lock:
        _v += 1


def version() -> int:
    with _lock:
        return _v
