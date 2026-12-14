#!/usr/bin/env python3
"""lecture-sum: transcribe audio (mlx-whisper) -> summarize (claude CLI) -> Obsidian notes."""
import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

DEFAULT_FOLDERS = {"lecture": "Lectures", "meeting": "Meetings", "memo": "Voice Memos"}


def app_home():
    return Path(os.environ.get("LECTURE_SUM_HOME") or "~/Library/Application Support/LectureSum").expanduser()


def load_settings():
    p = app_home() / "settings.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def default_vault():
    return os.environ.get("LECTURE_SUM_VAULT") or load_settings().get("vault_path")


def folders():
    return {**DEFAULT_FOLDERS, **(load_settings().get("folders") or {})}
DEFAULT_WHISPER = "mlx-community/whisper-large-v3-turbo"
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


# ---------- cache / transcribe ----------
def cache_dir():
    return Path(os.environ.get("LECTURE_SUM_CACHE") or "~/Library/Caches/lecture-sum").expanduser()


def cache_path(audio, whisper_model, lang):
    st = Path(audio).stat()
    raw = f"{Path(audio).resolve()}|{st.st_size}|{st.st_mtime}|{whisper_model}|{lang}"
    return cache_dir() / (hashlib.sha256(raw.encode()).hexdigest()[:16] + ".json")


def transcribe(audio, whisper_model, lang):
    import mlx_whisper  # lazy
    res = mlx_whisper.transcribe(
        str(audio), path_or_hf_repo=whisper_model, language=lang,
        condition_on_previous_text=False, verbose=False)
    return {
        "language": res.get("language", lang or "unknown"),
        "segments": [{"start": s["start"], "end": s["end"], "text": s["text"]}
                     for s in res.get("segments", [])],
        "whisper_model": whisper_model,
    }


def get_transcript(audio, whisper_model, lang, force=False):
    cp = cache_path(audio, whisper_model, lang)
    if cp.exists() and not force:
        print(f"♻️  ใช้ transcript ที่แคชไว้แล้ว ({cp.name}) — ข้ามการถอดเสียง")
        return json.loads(cp.read_text(encoding="utf-8"))
    print("🎙️  กำลังถอดเสียง…")
    t0 = time.time()
    data = transcribe(audio, whisper_model, lang)
    print(f"✅ ถอดเสียงเสร็จใน {time.time() - t0:.0f} วินาที")
    cp.parent.mkdir(parents=True, exist_ok=True)
    cp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return data


# ---------- output paths ----------
def resolve_output_dir(vault, type_, course):
    vault = Path(vault)
    if type_ == "meeting":
        d = vault / folders()["meeting"]
    elif type_ == "memo":
        d = vault / folders()["memo"]
    elif course:
        res = vault / folders()["lecture"]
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
        d = vault / folders()["lecture"]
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


# ---------- main ----------
def parse_args(argv=None):
    p = argparse.ArgumentParser(prog="lecture-sum", description="ถอดเสียง + สรุป แล้วเขียนโน้ตลง Obsidian")
    p.add_argument("audio")
    p.add_argument("--type", choices=["lecture", "meeting", "memo"], default="lecture")
    p.add_argument("--course")
    p.add_argument("--title")
    p.add_argument("--lang", default="auto")
    p.add_argument("--vault", default=None)
    p.add_argument("--model", default="sonnet")
    p.add_argument("--whisper-model", default=DEFAULT_WHISPER)
    p.add_argument("--no-summary", action="store_true")
    p.add_argument("--force-transcribe", action="store_true")
    return p.parse_args(argv)


def run(args):
    audio = Path(args.audio).expanduser()
    if not audio.is_file():
        raise CliError(f"❌ ไม่พบไฟล์เสียง: {audio}")
    audio = audio.resolve()
    if not find_ffprobe():
        raise CliError("❌ ไม่พบ ffprobe — ติดตั้งด้วย `brew install ffmpeg`")
    if not args.no_summary and not find_claude():
        raise CliError("❌ ไม่พบคำสั่ง `claude` ใน PATH (หรือใช้ --no-summary)")
    vault_str = args.vault or default_vault()
    if not vault_str:
        raise CliError("❌ ยังไม่ได้ตั้งค่า vault — ใช้ --vault PATH หรือตั้งค่าในแอป")
    vault = Path(vault_str).expanduser()
    if not vault.is_dir():
        raise CliError(f"❌ ไม่พบโฟลเดอร์ vault: {vault}")

    date, duration = probe_audio(audio)
    title = args.title or audio.stem
    lang = None if args.lang == "auto" else args.lang

    data = get_transcript(audio, args.whisper_model, lang, args.force_transcribe)
    segs = clean_segments(data["segments"])
    language = data.get("language", "unknown")
    lines = transcript_lines(segs)
    transcript_text = "\n".join(lines)
    dur = fmt_ts(duration)

    out_dir = resolve_output_dir(vault, args.type, args.course)
    summ_path, trans_path = unique_names(out_dir, date, title)

    fm = [("title", q(title)), ("created", date)]
    tfm = frontmatter(fm + [("tags", f"[transcript, {args.type}, lecture-sum]"),
                            ("source", q(audio)), ("language", language), ("duration", dur)])
    trans_path.write_text(f"{tfm}\n# 🎙️ {title} — transcript\n\n" + transcript_text + "\n", encoding="utf-8")
    print(f"📄 เขียน transcript แล้ว: {trans_path}")

    if args.no_summary:
        return 0

    prompt = build_prompt(args.type, title, args.course, date, language)
    print("🤖 กำลังสรุปด้วย Claude… (อาจใช้เวลาหลายนาที)")
    try:
        r = run_claude(prompt, transcript_text, args.model)
        ok = r.returncode == 0 and r.stdout.strip()
        err = r.stderr or ("" if ok else "(ผลลัพธ์ว่างเปล่า)")
    except subprocess.TimeoutExpired:
        ok, err = False, "timeout (เกิน 1200 วินาที)"
    if not ok:
        print("❌ สรุปไม่สำเร็จ:\n" + err[-1500:], file=sys.stderr)
        print("💡 รันคำสั่งเดิมซ้ำได้เลย จะใช้ transcript ที่แคชไว้ ไม่ต้องถอดเสียงใหม่", file=sys.stderr)
        print(f"   (transcript note เขียนไว้แล้วที่ {trans_path})", file=sys.stderr)
        return 1

    body = strip_model_wrappers(r.stdout)
    tags = [args.type, "lecture-sum"] + ([args.course] if args.course else [])
    sfm = frontmatter(fm + [("tags", "[" + ", ".join(tags) + "]"), ("source", q(audio)),
                            ("duration", dur), ("language", language)])
    footer = ["", "---", "## 🔗 ลิงก์ที่เกี่ยวข้อง", f"- [[{trans_path.stem}]]"]
    if args.type == "lecture" and args.course:
        course_dir = out_dir.parent
        if (course_dir / f"{course_dir.name} - สรุปวิชา.md").exists():
            footer.append(f"- [[{course_dir.name} - สรุปวิชา]]")
    summ_path.write_text(sfm + "\n" + body + "\n" + "\n".join(footer) + "\n", encoding="utf-8")
    print(f"✅ เสร็จแล้ว\n  สรุป:       {summ_path}\n  transcript: {trans_path}")
    return 0


def main(argv=None):
    args = parse_args(argv)
    try:
        return run(args)
    except CliError as e:
        print(e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
