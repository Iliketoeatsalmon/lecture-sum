"""Waveform peaks for the player UI."""
from __future__ import annotations

import os
import shutil
import sys
import subprocess
from array import array


def _ffmpeg() -> str:
    return shutil.which("ffmpeg") or ("/opt/homebrew/bin/ffmpeg" if os.path.exists("/opt/homebrew/bin/ffmpeg") else "ffmpeg")


def compute(path, n: int = 600) -> list[float]:
    """Return n values in 0..1 (max-abs per bucket, normalised to global max)."""
    r = subprocess.run(
        [_ffmpeg(), "-v", "error", "-i", str(path), "-ac", "1", "-ar", "200", "-f", "s16le", "-"],
        capture_output=True, timeout=600)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or b'').decode(errors='replace').strip()[:300] or f'ffmpeg exit {r.returncode}')
    raw = r.stdout[: len(r.stdout) // 2 * 2]
    samples = array("h")
    samples.frombytes(raw)
    if sys.byteorder == "big":
        samples.byteswap()
    total = len(samples)
    if total == 0:
        return [0.0] * n
    out = []
    for i in range(n):
        a = i * total // n
        b = max((i + 1) * total // n, a + 1)
        out.append(float(max(abs(s) for s in samples[a:b])))
    top = max(out)
    return [v / top for v in out] if top > 0 else [0.0] * n
