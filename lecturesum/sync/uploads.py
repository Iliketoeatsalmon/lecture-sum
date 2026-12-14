"""Resumable upload parts: <home>/sync/uploads/<id>.part (ids are 12-hex, never client paths)."""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from .. import paths

MAX_TOTAL = 2 * 1024 * 1024 * 1024

_locks: dict[str, threading.Lock] = {}
_guard = threading.Lock()
_busy: set[str] = set()


def acquire(upload_id: str) -> bool:
    """Mark the upload busy (one writer/finisher at a time). False when already busy."""
    with _guard:
        if upload_id in _busy:
            return False
        _busy.add(upload_id)
        return True


def release(upload_id: str) -> None:
    with _guard:
        _busy.discard(upload_id)


def open_part(upload_id: str):
    """Unbuffered append handle: every write reaches the file, so a dropped client keeps its bytes."""
    p = part_path(upload_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    return open(p, "ab", buffering=0)


def upload_lock(upload_id: str) -> threading.Lock:
    return lock_for("u" + upload_id)


def lock_for(key: str) -> threading.Lock:
    with _guard:
        return _locks.setdefault(key, threading.Lock())


class OffsetMismatch(Exception):
    def __init__(self, offset: int):
        self.offset = offset


class TooLarge(Exception):
    pass


def part_path(upload_id: str) -> Path:
    return paths.home() / "sync" / "uploads" / f"{upload_id}.part"


def offset(upload_id: str) -> int:
    try:
        return part_path(upload_id).stat().st_size
    except OSError:
        return 0


def append(upload_id: str, at: int, data: bytes) -> int:
    """Append `data` at offset `at`; returns the new offset."""
    p = part_path(upload_id)
    with upload_lock(upload_id):
        cur = offset(upload_id)
        if at != cur:
            raise OffsetMismatch(cur)
        if cur + len(data) > MAX_TOTAL:
            raise TooLarge()
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "ab") as f:
            f.write(data)
        return cur + len(data)


def discard(upload_id: str) -> None:
    try:
        os.unlink(part_path(upload_id))
    except OSError:
        pass


def sweep_uploads(max_age_h: float = 48) -> int:
    d = paths.home() / "sync" / "uploads"
    n, cutoff = 0, time.time() - max_age_h * 3600
    if not d.is_dir():
        return 0
    for p in d.glob("*.part"):
        try:
            if p.stat().st_mtime < cutoff:
                p.unlink()
                n += 1
        except OSError:
            pass
    return n
