"""lecture-sum CLI (v0 behavior) plus `app` subcommand."""
import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

from . import config, core
from .core import CliError

DEFAULT_WHISPER = config.DEFAULTS["whisper_model"]


# ---------- vault ----------
def default_vault():
    return os.environ.get("LECTURE_SUM_VAULT") or config.load().get("vault_path")


# ---------- cache / transcribe ----------
def cache_dir():
    return Path(os.environ.get("LECTURE_SUM_CACHE") or "~/Library/Caches/lecture-sum").expanduser()


def cache_path(audio, whisper_model, lang):
    st = Path(audio).stat()
    raw = f"{Path(audio).resolve()}|{st.st_size}|{st.st_mtime}|{whisper_model}|{lang}"
    return cache_dir() / (hashlib.sha256(raw.encode()).hexdigest()[:16] + ".json")


def transcribe(audio, whisper_model, lang):
    from .transcribe import get_backend
    data = get_backend().transcribe(audio, whisper_model, lang)
    return {**data, "whisper_model": whisper_model}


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
    if not core.find_ffprobe():
        raise CliError("❌ ไม่พบ ffprobe — ติดตั้งด้วย `brew install ffmpeg`")
    if not args.no_summary and not core.find_claude():
        raise CliError("❌ ไม่พบคำสั่ง `claude` ใน PATH (หรือใช้ --no-summary)")
    vault_str = args.vault or default_vault()
    if not vault_str:
        raise CliError("❌ ยังไม่ได้ตั้งค่า vault — ใช้ --vault PATH หรือตั้งค่าในแอป")
    vault = Path(vault_str).expanduser()
    if not vault.is_dir():
        raise CliError(f"❌ ไม่พบโฟลเดอร์ vault: {vault}")

    date, duration = core.probe_audio(audio)
    title = args.title or audio.stem
    lang = None if args.lang == "auto" else args.lang

    data = get_transcript(audio, args.whisper_model, lang, args.force_transcribe)
    segs = core.clean_segments(data["segments"])
    language = data.get("language", "unknown")
    kw = dict(vault=vault, type_=args.type, course=args.course, title=title, date=date,
              duration=duration, language=language, audio_path=audio, segments=segs)

    if args.no_summary:
        _, trans_path = core.write_notes(**kw, summary_md=None)
        print(f"📄 เขียน transcript แล้ว: {trans_path}")
        return 0

    print("🤖 กำลังสรุปด้วย Claude… (อาจใช้เวลาหลายนาที)")
    try:
        summary_md = core.summarize(args.type, title, args.course, date, language,
                                    "\n".join(core.transcript_lines(segs)), args.model)
    except core.SummaryError as e:
        _, trans_path = core.write_notes(**kw, summary_md=None)
        print(f"📄 เขียน transcript แล้ว: {trans_path}")
        print("❌ สรุปไม่สำเร็จ:\n" + str(e)[-1500:], file=sys.stderr)
        print("💡 รันคำสั่งเดิมซ้ำได้เลย จะใช้ transcript ที่แคชไว้ ไม่ต้องถอดเสียงใหม่", file=sys.stderr)
        print(f"   (transcript note เขียนไว้แล้วที่ {trans_path})", file=sys.stderr)
        return 1

    summ_path, trans_path = core.write_notes(**kw, summary_md=summary_md)
    print(f"📄 เขียน transcript แล้ว: {trans_path}")
    print(f"✅ เสร็จแล้ว\n  สรุป:       {summ_path}\n  transcript: {trans_path}")
    return 0


def run_app():
    try:
        from lecturesum import desktop
    except ImportError as e:
        if e.name != "lecturesum.desktop":
            raise
        print("ยังไม่ได้ติดตั้งหน้าจอแอป (lecturesum.desktop) — ยังใช้ได้เฉพาะโหมดคำสั่ง", file=sys.stderr)
        return 1
    return desktop.run() or 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "app":
        return run_app()
    args = parse_args(argv)
    try:
        return run(args)
    except CliError as e:
        print(e, file=sys.stderr)
        return 1
