"""Pure helpers for native recording: PCM level math, ffmpeg command, device list, orphan cleanup."""
from __future__ import annotations

import array
import math
import os
import re
import shutil
import subprocess
import sys

from . import paths, peaks

STOP_WAIT = 10.0
SILENCE_DB = -80.0
SILENCE_S = 10.0
STALL_S = 10.0
HEADER_MAX = 2048  # an empty_moov fragmented mp4 with no audio is smaller than this
PERM_MSG = ("ไม่ได้รับสิทธิ์ไมโครโฟน — เปิด System Settings › Privacy & Security › Microphone "
            "แล้วเปิดสิทธิ์ให้ Lecture Sum")
SILENT_MSG = "ไม่ได้ยินเสียงจากไมค์ — ตรวจว่าเลือกไมค์ถูกตัวในตั้งค่า"
STALL_MSG = "ไมค์ไม่ส่งเสียงมา"
_PERM_WORDS = ("not authorized", "operation not permitted", "denied")


def available() -> bool:
    return sys.platform == "darwin" and bool(
        shutil.which("ffmpeg") or os.path.exists("/opt/homebrew/bin/ffmpeg"))


def pcm_db(data: bytes) -> float | None:
    """RMS of 16-bit little-endian PCM in dBFS (-120 for digital silence); None if no samples."""
    data = data[: len(data) // 2 * 2]
    if not data:
        return None
    a = array.array("h")
    a.frombytes(data)
    if sys.byteorder == "big":
        a.byteswap()
    rms = math.sqrt(sum(x * x for x in a) / len(a))
    return 20 * math.log10(rms / 32768) if rms > 0 else -120.0


def db_to_level(db: float) -> float:
    return max(0.0, min(1.0, (db + 60.0) / 60.0))


def classify_exit(stderr: str, had_pcm: bool) -> tuple[bool, str]:
    """-> (is_permission_problem, message)."""
    low = stderr.lower()
    if any(w in low for w in _PERM_WORDS) or (not had_pcm and "input/output error" in low):
        return True, PERM_MSG
    tail = " ".join(stderr.split())[-200:]
    return False, "เปิดไมค์ไม่สำเร็จ" + (f": {tail}" if tail else "")


def parse_devices(text: str) -> list[dict]:
    dev = re.compile(r"\]\s+\[(\d+)\]\s+(.+?)\s*$")
    out, in_audio = [], False
    for line in text.splitlines():
        if "AVFoundation audio devices" in line:
            in_audio = True
        elif "AVFoundation video devices" in line:
            in_audio = False
        elif in_audio and (m := dev.search(line)):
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
    return [peaks._ffmpeg(), "-y", "-hide_banner", "-nostats", "-loglevel", "error",
            "-f", "avfoundation", "-i", f":{device or 'default'}",
            "-map", "0:a", "-ac", "1", "-ar", "48000", "-c:a", "aac", "-b:a", "96k",
            "-f", "mp4", "-movflags", "+frag_keyframe+empty_moov+default_base_moof",
            "-frag_duration", "1000000", "-flush_packets", "1", path,
            "-map", "0:a", "-ac", "1", "-ar", "8000", "-f", "s16le", "-flush_packets", "1", "pipe:1"]


def _pid_file():
    return paths.home() / "native.pid"


def kill_orphan() -> None:
    """Terminate an avfoundation ffmpeg left over from a previous (crashed) run of the app."""
    try:
        pid = int(_pid_file().read_text().strip())
        os.kill(pid, 0)
        cmd = subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True,
                             text=True, timeout=5).stdout
        if "avfoundation" in cmd:
            os.kill(pid, 15)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    try:
        _pid_file().unlink()
    except OSError:
        pass
