"""Generate a study pack from a slide PDF via `claude -p` with the Read tool."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from . import core

PROMPT = Path(__file__).parent / "prompts" / "slides.md"
MAX_PAGES = 300
CHUNK = 20


def chunks(pages: int) -> str:
    return ", ".join(f'"{s}-{min(s + CHUNK - 1, pages)}"' for s in range(1, pages + 1, CHUNK))


class PackInputError(core.SummaryError):
    """Bad input (not a claude failure)."""


def _field(v, cap=200) -> str:
    v = re.sub(r"[\x00-\x1f\x7f\u2028\u2029]+", " ", str(v or "-"))
    return " ".join(v.split())[:cap].replace('"', "'") or "-"


def build_prompt(*, pdf_path, pages, title, course) -> str:
    text = PROMPT.read_text(encoding="utf-8")
    vals = {"pdf_path": _field(pdf_path, 1000), "pages": str(int(pages)), "title": _field(title),
            "course": _field(course), "chunks": chunks(int(pages))}
    return re.sub(r"\{(\w+)\}", lambda m: vals.get(m.group(1), m.group(0)), text)


def run(*, pdf_path, pages, title, course, model, timeout=1200) -> str:
    if pages > MAX_PAGES:
        raise PackInputError("ไฟล์ยาวเกินไป — แยกเป็นบทก่อน")
    prompt = build_prompt(pdf_path=pdf_path, pages=pages, title=title, course=course)
    argv = ["claude", "-p", "--model", model, "--tools", "Read", "--allowedTools", "Read",
            "--add-dir", str(Path(pdf_path).parent), "--no-session-persistence", prompt]
    try:
        r = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise core.SummaryError(f"timeout (เกิน {timeout} วินาที)") from None
    except FileNotFoundError:
        raise core.SummaryError("ไม่พบคำสั่ง claude") from None
    if r.returncode != 0:
        raise core.SummaryError(r.stderr or f"claude exited with code {r.returncode}")
    out = core.strip_model_wrappers(r.stdout or "")
    if not out:
        raise core.SummaryError("(ผลลัพธ์ว่างเปล่า)")
    return out
