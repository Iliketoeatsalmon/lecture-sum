"""Generate a study pack from a slide PDF via `claude -p` with the Read tool."""
from __future__ import annotations

import subprocess
from pathlib import Path

from . import core

PROMPT = Path(__file__).parent / "prompts" / "slides.md"
MAX_PAGES = 300
CHUNK = 20


def chunks(pages: int) -> str:
    return ", ".join(f'"{s}-{min(s + CHUNK - 1, pages)}"' for s in range(1, pages + 1, CHUNK))


def build_prompt(*, pdf_path, pages, title, course) -> str:
    text = PROMPT.read_text(encoding="utf-8")
    vals = {"{pdf_path}": str(pdf_path), "{pages}": str(pages), "{title}": title,
            "{course}": course or "-", "{chunks}": chunks(pages)}
    for k, v in vals.items():
        text = text.replace(k, v)
    return text


def run(*, pdf_path, pages, title, course, model, timeout=1200) -> str:
    if pages > MAX_PAGES:
        raise core.SummaryError("ไฟล์ยาวเกินไป — แยกเป็นบทก่อน")
    prompt = build_prompt(pdf_path=pdf_path, pages=pages, title=title, course=course)
    argv = ["claude", "-p", "--model", model, "--allowedTools", "Read",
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
