"""Core logic: cleaning, output paths, summarizing, note writing."""
import datetime as dt
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from . import config

TYPES = ("lecture", "meeting", "memo")
PROMPT_DIR = Path(__file__).resolve().parent / "prompts"


class CliError(Exception):
    pass


# ---------- helpers ----------
def fmt_ts(seconds):
    s = int(max(0, seconds))
    return f"{s // 3600}:{(s % 3600) // 60:02d}:{s % 60:02d}"


_REPEAT = re.compile(r"(.{1,8}?)\1{7,}")
_PUNCT_ONLY = re.compile(r"^[\W_]*$", re.UNICODE)


def clean_segments(segments):
    out = []
    prev = None
    for seg in segments:
        text = (seg.get("text") or "").strip()
        if not text or _PUNCT_ONLY.match(text):
            continue
        text = _REPEAT.sub(r"\1", text).strip()
        if not text or text == prev:
            continue
        out.append({**seg, "text": text})
        prev = text
    return out


def transcript_lines(segments):
    return [f"[{fmt_ts(s['start'])}] {s['text']}" for s in segments]


def sanitize_title(t):
    return t.replace("/", "-").replace(":", "-").strip()


def sanitize_course(c):
    c = sanitize_title(c.replace("\\", "-")).lstrip(".").strip()
    if not c or ".." in c:
        raise CliError("ชื่อวิชาไม่ถูกต้อง")
    return c


# ---------- probing ----------
def find_ffprobe():
    return shutil.which("ffprobe") or ("/opt/homebrew/bin/ffprobe" if os.path.exists("/opt/homebrew/bin/ffprobe") else None)


def find_claude():
    return shutil.which("claude")


def probe_audio(path):
    """Return (date 'YYYY-MM-DD', duration seconds)."""
    ffprobe = find_ffprobe()
    date, duration = None, 0.0
    try:
        r = subprocess.run(
            [ffprobe, "-v", "quiet", "-print_format", "json",
             "-show_entries", "format=duration:format_tags=creation_time", str(path)],
            capture_output=True, text=True, timeout=60)
        fmt = json.loads(r.stdout or "{}").get("format", {})
        duration = float(fmt.get("duration") or 0)
        ct = fmt.get("tags", {}).get("creation_time")
        if ct:
            d = dt.datetime.fromisoformat(ct.replace("Z", "+00:00"))
            if d.tzinfo is None:
                d = d.replace(tzinfo=dt.timezone.utc)
            date = d.astimezone().strftime("%Y-%m-%d")
    except Exception:
        pass
    if not date:
        date = dt.datetime.fromtimestamp(Path(path).stat().st_mtime).strftime("%Y-%m-%d")
    return date, duration


# ---------- output paths ----------
def resolve_output_dir(vault, type_, course, folders):
    vault = Path(vault)
    if type_ == "meeting":
        d = vault / folders["meeting"]
    elif type_ == "memo":
        d = vault / folders["memo"]
    elif course:
        course = sanitize_course(course)
        res = vault / folders["lecture"]
        matches = []
        if res.is_dir():
            matches = sorted(p for p in res.iterdir()
                             if p.is_dir() and course.lower() in p.name.lower())
        if len(matches) > 1:
            raise CliError("พบโฟลเดอร์วิชาที่ตรงกับ '%s' มากกว่า 1 โฟลเดอร์: %s\nระบุชื่อให้เฉพาะเจาะจงขึ้น"
                           % (course, ", ".join(p.name for p in matches)))
        course_dir = matches[0] if matches else res / course
        d = course_dir / "Lectures"
    else:
        d = vault / folders["lecture"]
    d.mkdir(parents=True, exist_ok=True)
    return d


def unique_names(out_dir, date, title):
    base = f"{date} {sanitize_title(title)}"
    n = 1
    while True:
        stem = base if n == 1 else f"{base} ({n})"
        summ, trans = out_dir / f"{stem}.md", out_dir / f"{stem} - transcript.md"
        if not summ.exists() and not trans.exists():
            return summ, trans
        n += 1


# ---------- summarize ----------
def build_prompt(type_, title, course, date, language):
    if type_ not in TYPES:
        raise ValueError(f"unknown type: {type_}")
    text = (PROMPT_DIR / f"{type_}.md").read_text(encoding="utf-8")
    for k, v in {"{title}": title, "{course}": course or "-", "{date}": date, "{language}": language}.items():
        text = text.replace(k, v)
    return text


def run_claude(prompt, transcript_text, model):
    return subprocess.run(
        ["claude", "-p", "--model", model, "--tools", "", "--no-session-persistence", prompt],
        input=transcript_text, capture_output=True, text=True, timeout=1200)


def strip_model_wrappers(text):
    text = text.strip()
    text = re.sub(r"\A```[a-zA-Z]*\n", "", text)
    text = re.sub(r"\n```\s*\Z", "", text)
    m = re.match(r"\A---\n.*?\n---\n", text, re.S)
    if m:
        text = text[m.end():]
    return text.strip()


def frontmatter(fields):
    lines = ["---"]
    for k, v in fields:
        lines.append(f"{k}: {v}")
    lines.append("---")
    return "\n".join(lines) + "\n"


def q(s):
    return '"' + str(s).replace('"', '\\"') + '"'


class SummaryError(Exception):
    pass


def summarize(type_, title, course, date, language, transcript_text, model):
    prompt = build_prompt(type_, title, course, date, language)
    try:
        r = run_claude(prompt, transcript_text, model)
    except subprocess.TimeoutExpired:
        raise SummaryError("timeout (เกิน 1200 วินาที)")
    if r.returncode != 0:
        raise SummaryError(r.stderr or f"claude exited with code {r.returncode}")
    if not r.stdout.strip():
        raise SummaryError("(ผลลัพธ์ว่างเปล่า)")
    return r.stdout


def write_notes(*, vault, type_, course, title, date, duration, language,
                audio_path, segments, summary_md):
    out_dir = resolve_output_dir(vault, type_, course, config.load()["folders"])
    summ_path, trans_path = unique_names(out_dir, date, title)
    dur = fmt_ts(duration)
    fm = [("title", q(title)), ("created", date)]
    tfm = frontmatter(fm + [("tags", f"[transcript, {type_}, lecture-sum]"),
                            ("source", q(audio_path)), ("language", language), ("duration", dur)])
    trans_path.write_text(f"{tfm}\n# 🎙️ {title} — transcript\n\n"
                          + "\n".join(transcript_lines(segments)) + "\n", encoding="utf-8")
    if summary_md is None:
        return None, trans_path
    body = strip_model_wrappers(summary_md)
    tags = [type_, "lecture-sum"] + ([course] if course else [])
    sfm = frontmatter(fm + [("tags", "[" + ", ".join(tags) + "]"), ("source", q(audio_path)),
                            ("duration", dur), ("language", language)])
    footer = ["", "---", "## 🔗 ลิงก์ที่เกี่ยวข้อง", f"- [[{trans_path.stem}]]"]
    if type_ == "lecture" and course:
        course_dir = out_dir.parent
        if (course_dir / f"{course_dir.name} - สรุปวิชา.md").exists():
            footer.append(f"- [[{course_dir.name} - สรุปวิชา]]")
    summ_path.write_text(sfm + "\n" + body + "\n" + "\n".join(footer) + "\n", encoding="utf-8")
    return summ_path, trans_path
