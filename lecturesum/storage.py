"""Audio file storage: per-month layout under a configurable dir, external-volume awareness."""
from __future__ import annotations

import datetime as dt
import os
import shutil
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from . import fs_guard

_USED_TTL = 60.0
_used_cache: dict[str, tuple[float, int]] = {}


class StorageUnavailable(Exception):
    pass


@dataclass
class StorageStatus:
    path: str
    available: bool
    volume_name: str | None
    free_bytes: int
    used_bytes: int
    pending: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


def _volume(p: Path) -> tuple[str, Path | None]:
    """Return (volume_name, volume_root). Root is None for the internal disk."""
    parts = p.parts
    if len(parts) >= 3 and parts[1] == "Volumes":
        return parts[2], Path("/", "Volumes", parts[2])
    return "Macintosh HD", None


def _nearest_existing(p: Path) -> Path:
    while not p.exists() and p != p.parent:
        p = p.parent
    return p


def _available(p: Path) -> bool:
    _, root = _volume(p)
    if root is not None and not root.is_dir():
        return False
    if p.is_dir():
        return True
    anc = _nearest_existing(p)
    return anc.is_dir() and os.access(anc, os.W_OK)


def _used_bytes(p: Path) -> int:
    key = str(p)
    hit = _used_cache.get(key)
    now = time.monotonic()
    if hit and now - hit[0] < _USED_TTL:
        return hit[1]
    total = 0
    if p.is_dir():
        for dirpath, _, files in os.walk(p):
            for f in files:
                try:
                    total += os.path.getsize(os.path.join(dirpath, f))
                except OSError:
                    pass
    _used_cache[key] = (now, total)
    return total


_last_used: dict[str, int] = {}


def status(audio_dir: str, timeout: float = 3.0) -> StorageStatus:
    p = Path(audio_dir).expanduser()
    name, _ = _volume(p)

    def probe():
        avail = _available(p)
        return avail, (shutil.disk_usage(_nearest_existing(p)).free if avail else 0)

    ok, res, pending = fs_guard.timed_out(probe, timeout, key=("status", str(p)))
    if not ok:  # blocked on a macOS folder-permission prompt (pending) or failed
        return StorageStatus(path=audio_dir, available=False, volume_name=name,
                             free_bytes=0, used_bytes=0, pending=pending)
    # the (possibly slow) size scan is separate: a big SSD is slow, not permission-pending
    uok, used, _ = fs_guard.timed_out(lambda: _used_bytes(p), timeout, key=("used", str(p)))
    if uok:
        _last_used[str(p)] = used
    else:
        used = _last_used.get(str(p), 0)
    return StorageStatus(path=audio_dir, available=res[0], volume_name=name,
                         free_bytes=res[1], used_bytes=used)


def _require(p: Path) -> None:
    if not _available(p):
        raise StorageUnavailable(f"ไม่พบหรือเข้าถึงโฟลเดอร์เก็บเสียงได้: {p}")


def _month_dir(root: Path) -> Path:
    d = root / dt.datetime.now().strftime("%Y-%m")
    d.mkdir(parents=True, exist_ok=True)
    return d


def allocate(audio_dir: str, job_id: str, ext: str) -> Path:
    root = Path(audio_dir).expanduser()

    def prepare():
        try:
            _require(root)
            return "ok", _month_dir(root)
        except StorageUnavailable as e:
            return "unavailable", str(e)
        except OSError as e:  # PermissionError, read-only volume, ...
            return "oserror", f"เขียนที่เก็บเสียงไม่ได้: {e.strerror or e}"

    ok, res, pending = fs_guard.timed_out(prepare, key=("alloc", str(root)))
    if pending:
        raise StorageUnavailable("รออนุญาตให้ Lecture Sum เข้าถึงโฟลเดอร์ (ดูหน้าต่างของ macOS)")
    if not ok:
        raise StorageUnavailable(f"เข้าถึงที่เก็บเสียงไม่ได้: {root}")
    kind, val = res
    if kind != "ok":
        raise StorageUnavailable(val)
    return val / f"{job_id}.{ext}"


def import_file(src: Path, audio_dir: str, job_id: str, ext: str | None = None) -> Path:
    ext = ext or Path(src).suffix.lstrip(".") or "bin"
    dst = allocate(audio_dir, job_id, ext)
    try:
        shutil.copy2(src, dst)
    except BaseException:
        _unlink(dst)
        raise
    return dst


def _unlink(p) -> None:
    try:
        os.unlink(p)
    except OSError:
        pass


def is_reachable(path: str | None) -> bool:
    return bool(path) and Path(path).exists()


def move_all(paths: list[str], new_dir: str, on_progress, on_moved=None) -> dict[str, str]:
    """Move audio files into new_dir, keeping their <YYYY-MM>/<file> layout.

    on_progress receives one argument, a (done, total) tuple, after each path.
    on_moved(old, new) is called right after each file lands, so callers can
    persist progress even if a later file fails; a partial destination is removed.
    Missing source paths are skipped (absent from the result) but still count
    toward progress so the callback reaches total.
    """
    root = Path(new_dir).expanduser()
    _require(root)
    total = len(paths)
    result: dict[str, str] = {}
    for done, old in enumerate(paths, start=1):
        src = Path(old)
        if src.exists():
            dst = root / src.parent.name / src.name
            dst.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.move(str(src), str(dst))
            except BaseException:
                if src.exists():
                    _unlink(dst)
                raise
            result[old] = str(dst)
            if on_moved:
                on_moved(old, str(dst))
        on_progress((done, total))
    return result
