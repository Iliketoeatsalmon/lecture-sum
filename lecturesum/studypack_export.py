"""Export a study pack (PDF copy + Obsidian note) into the vault."""
from __future__ import annotations

import hashlib
import re
import shutil
from pathlib import Path

from . import core, fs_guard

_PAGE = re.compile(r"\[p\.(\d+)(?:[–-](\d+))?\]")
_DETAILS = re.compile(r"<details>\s*<summary>(.*?)</summary>(.*?)</details>", re.S)


def _callout(m: re.Match) -> str:
    lines = [ln.rstrip() for ln in m.group(2).strip("\n").splitlines()]
    out = [f"> [!example]- {m.group(1).strip()}"]
    out += [f"> {ln}" if ln else ">" for ln in lines]
    return "\n".join(out)


def to_obsidian_md(pack_md: str, *, pdf_name: str) -> str:
    text = _DETAILS.sub(_callout, pack_md)
    return _PAGE.sub(lambda m: f"[[{pdf_name}#page={m.group(1)}|{m.group(0)[1:-1]}]]", text)


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _guard(fn, vault):
    ok, res = fs_guard.run(fn, timeout=30, key=("vault_write", str(vault)))
    if not ok:
        raise core.SummaryError("รออนุญาตให้เข้าถึงโฟลเดอร์ Obsidian")
    return res


def _export(doc, course_name, pack_md, vault, folders, date) -> str:
    out = core.resolve_output_dir(vault, "lecture", course_name, folders).parent / "Slides"
    out.mkdir(parents=True, exist_ok=True)
    title = core.sanitize_title(doc.title)
    src = Path(doc.path)
    pdf = out / f"{title}.pdf"
    n = 2
    while pdf.exists() and _sha(pdf) != doc.sha256:
        pdf = out / f"{title} ({n}).pdf"
        n += 1
    if not pdf.exists():
        shutil.copyfile(src, pdf)
    note = None
    if doc.note_path:
        p = Path(doc.note_path)
        if p.parent == out and p.is_file():
            note = p
    note = note or out / f"{date} {title} - ชุดทบทวน.md"
    course_dir = out.parent
    body = to_obsidian_md(core.strip_model_wrappers(pack_md), pdf_name=pdf.name)
    fm = core.frontmatter([("title", core.q(doc.title)), ("created", date),
                           ("tags", f"[slides, lecture-sum, {course_name}]"), ("source", core.q(pdf.name))])
    footer = []
    if (course_dir / f"{course_dir.name} - สรุปวิชา.md").exists():
        footer = ["", "---", f"- [[{course_dir.name} - สรุปวิชา]]"]
    note.write_text(fm + "\n" + body + "\n" + "\n".join(footer) + ("\n" if footer else ""), encoding="utf-8")
    return str(note)


def export(doc, course_name, pack_md, *, vault, folders, date) -> str:
    return _guard(lambda: _export(doc, course_name, pack_md, vault, folders, date), vault)
