# Lecture Sum App — Phase 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the working v0 CLI into a double-clickable macOS app (glass dashboard UI from `docs/design/mockup-v3.html`) with import, in-app recording, a job queue, a lecture page with click-to-play timestamps, configurable audio storage (external SSD aware), settings/onboarding, and a one-line installer from a public GitHub repo.

**Architecture:** One Python process: pywebview window (main thread) loads a FastAPI app served by uvicorn on `127.0.0.1:<random port>` (thread), plus one worker thread that processes jobs one at a time (mlx-whisper → `claude -p` → Obsidian notes). State lives in SQLite + `settings.json` under `~/Library/Application Support/LectureSum/`. Frontend is plain HTML/CSS/JS (no build step).

**Tech Stack:** Python ≥3.11 managed by `uv`, FastAPI, uvicorn, python-multipart, pywebview (cocoa), mlx-whisper, huggingface_hub (comes with mlx-whisper), SQLite (stdlib), ffmpeg/ffprobe CLI, `claude` CLI, vanilla JS, `marked` (vendored).

**Spec:** `docs/superpowers/specs/2026-12-14-lecture-sum-app-design.md` — read it before any task.

## Global Constraints

- macOS on Apple Silicon only for Phase 1; transcription backend must sit behind `lecturesum.transcribe.get_backend()` so Windows can be added later.
- Whisper language defaults to auto-detect (`None`). Never default to `"th"`.
- Default whisper model: `mlx-community/whisper-large-v3-turbo`; call with `condition_on_previous_text=False`.
- Summaries: `claude -p --model <model> --tools "" --no-session-persistence <prompt>` with transcript on stdin. Never use `--bare`.
- Server binds `127.0.0.1` only.
- App data dir: `~/Library/Application Support/LectureSum/`, overridable by env `LECTURE_SUM_HOME` (all tests must set it to a tmp dir).
- Public repo: no personal paths, names, or real course codes in code, defaults, README, or tests (use fake data like `CS101 Circuits`).
- CLI command name stays `lecture-sum` (v0 compatibility); Python package is `lecturesum`.
- UI language: Thai labels with English technical terms, matching the mockup.
- Every file one responsibility, aim < 400 lines.
- Tests: `uv run pytest -q` must pass after every task; no network, no real whisper, no real claude in tests.
- Commits end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Never force-push. Never push to `main` except Task 0's initial publish (explicitly approved).

---

## File Map

| File | Responsibility |
|---|---|
| `pyproject.toml` | uv project, deps, `lecture-sum` script entry |
| `lecture_sum.py` | thin shim → `lecturesum.cli:main` (keeps v0 wrapper working) |
| `lecturesum/paths.py` | app home dir, db path, settings path, lock path |
| `lecturesum/config.py` | load/save `settings.json` with defaults |
| `lecturesum/core.py` | v0 pipeline functions (clean, probe, notes, prompts, claude) |
| `lecturesum/cli.py` | `lecture-sum <audio>` and `lecture-sum app` |
| `lecturesum/transcribe/__init__.py` | `get_backend()` |
| `lecturesum/transcribe/mlx_backend.py` | mlx-whisper wrapper + model ready/download |
| `lecturesum/db.py` | SQLite schema, `Job` dataclass, CRUD, pins, peaks cache |
| `lecturesum/storage.py` | audio dir status, allocate/import/move files |
| `lecturesum/worker.py` | job queue thread, progress, retry, startup recovery |
| `lecturesum/events.py` | change counter for SSE |
| `lecturesum/server.py` | FastAPI app factory + routes (jobs, settings, status, SSE, audio, peaks) |
| `lecturesum/recording.py` | recording routes + caffeinate management |
| `lecturesum/peaks.py` | waveform peaks via ffmpeg |
| `lecturesum/health.py` | claude check, model readiness |
| `lecturesum/desktop.py` | pywebview window, uvicorn thread, single instance, js_api folder picker |
| `lecturesum/web/index.html`, `app.css`, `app.js`, `views/*.js`, `vendor/marked.min.js` | frontend |
| `packaging/make_icon.py` | dependency-free PNG icon generator |
| `packaging/build_app.sh` | builds `Lecture Sum.app` |
| `install.sh` | one-line installer / updater / `--uninstall` |
| `tests/…` | pytest per module |

---

### Task 0: Scrub personal data, settings file, publish repo

**Files:**
- Modify: `lecture_sum.py` (remove `DEFAULT_VAULT`; vault from `--vault` → env `LECTURE_SUM_VAULT` → `settings.json` `vault_path`)
- Modify: `README.md`, `tests/test_lecture_sum.py` (replace `<real course code> …` with `CS101 Circuits`, `CS101`)
- Modify: `lecture_sum.py` `resolve_output_dir` to take folder names from settings `folders` with defaults `{"lecture": "Lectures", "meeting": "Meetings", "memo": "Voice Memos"}`

**Interfaces:**
- Produces: `settings.json` at `$LECTURE_SUM_HOME` or `~/Library/Application Support/LectureSum/settings.json`, keys `vault_path`, `folders`.

- [ ] **Step 1: Update tests first**

In `tests/test_lecture_sum.py` replace every `<real course> Power Electronics` → `CS101 Circuits`, `<real course> Power` → `CS101 Circuits`, `"<real course code>"` → `"CS101"`, and the tag assertion to `tags: [lecture, lecture-sum, CS101]`. Change every `"04 - Resources"` path in tests to `"Lectures"`, `"01 - Projects" / "Meetings"` → `"Meetings"`, `"02 - Ideas"` → `"Voice Memos"`. Add:

```python
def test_vault_from_settings_file(tmp_path, monkeypatch):
    home = tmp_path / "home"; home.mkdir()
    vault = tmp_path / "v"; vault.mkdir()
    (home / "settings.json").write_text(json.dumps({"vault_path": str(vault)}))
    monkeypatch.setenv("LECTURE_SUM_HOME", str(home))
    monkeypatch.delenv("LECTURE_SUM_VAULT", raising=False)
    assert ls.default_vault() == str(vault)

def test_no_vault_configured_errors(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LECTURE_SUM_HOME", str(tmp_path))
    monkeypatch.delenv("LECTURE_SUM_VAULT", raising=False)
    audio = tmp_path / "a.m4a"; audio.write_bytes(b"x")
    monkeypatch.setattr(ls, "find_ffprobe", lambda: "/bin/true")
    monkeypatch.setattr(ls, "find_claude", lambda: "/bin/true")
    assert ls.main([str(audio)]) == 1
    assert "vault" in capsys.readouterr().err

def test_custom_folders_from_settings(tmp_path, monkeypatch):
    home = tmp_path / "home"; home.mkdir()
    (home / "settings.json").write_text(json.dumps({"folders": {"lecture": "04 - Resources", "meeting": "01 - Projects/Meetings", "memo": "02 - Ideas"}}))
    monkeypatch.setenv("LECTURE_SUM_HOME", str(home))
    assert ls.resolve_output_dir(tmp_path, "memo", None) == tmp_path / "02 - Ideas"
```
(add `import json` at top). Every existing test that calls `ls.main` must also `monkeypatch.setenv("LECTURE_SUM_HOME", str(tmp_path))`.

- [ ] **Step 2: Run tests, expect failures** — `.venv/bin/python -m pytest -q` → FAIL (`default_vault` missing, folder names).

- [ ] **Step 3: Implement**

```python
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
```
`resolve_output_dir`: meeting → `vault / folders()["meeting"]`; memo → `vault / folders()["memo"]`; lecture → course matching inside `vault / folders()["lecture"]` (same matching rules as now), course notes go to `<course dir>/Lectures`, no course → `vault / folders()["lecture"]`. `parse_args`: `--vault` default `None`; in `run()`: `vault = args.vault or default_vault()`; if falsy → `CliError("❌ ยังไม่ได้ตั้งค่า vault — ใช้ --vault PATH หรือตั้งค่าในแอป")`. README: generic examples (`--course CS101`), document `settings.json` and `LECTURE_SUM_VAULT`.

- [ ] **Step 4: Run tests** → all pass.

- [ ] **Step 5: Write the owner's local settings (reviewer does this, not in repo)** — `~/Library/Application Support/LectureSum/settings.json` with the owner's vault path and PARA folders, so the installed v0 command keeps working.

- [ ] **Step 6: Commit on `main`, create public repo, push, rebase feature branch**

```bash
git checkout main && git add -A && git commit -m "chore: remove personal defaults; settings.json for vault + folders"
gh repo create lecture-sum --public --source . --remote origin --push \
  --description "Record → transcribe locally (Whisper) → summarize with Claude → Obsidian notes. macOS app."
git checkout feat/app-phase1 && git rebase main
```

---

### Task 1: Spike — microphone inside pywebview from an .app bundle

Throwaway probe; output is a decision recorded in `docs/notes/mic-spike.md`: `RECORD_MODE = webview` or `browser`.

**Files:**
- Create: `packaging/spike_mic/` (scratch, delete after), `docs/notes/mic-spike.md`

- [ ] **Step 1:** In a scratch venv `uv venv /tmp/spike && uv pip install --python /tmp/spike pywebview`, write `spike.py` that opens `webview.create_window("mic", html=PAGE)` where PAGE has a button calling `navigator.mediaDevices.getUserMedia({audio:true})` then `MediaRecorder` for 3 s and shows `recorder.mimeType`, chunk sizes, or the error name.
- [ ] **Step 2:** Wrap it in a minimal bundle `Spike.app/Contents/{Info.plist, MacOS/spike}` where Info.plist has `CFBundleIdentifier=dev.lecturesum.spike`, `NSMicrophoneUsageDescription`, and `MacOS/spike` is a bash script `exec /tmp/spike/bin/python /path/spike.py`. Launch with `open Spike.app`.
- [ ] **Step 3:** Record result (permission prompt shown? mimeType? bytes > 0? error?). If pywebview's Cocoa backend denies media capture, check whether pywebview exposes a setting for it (search its source for `requestMediaCapturePermission`); if a ≤20-line monkeypatch of the WKUIDelegate makes it work, document the patch.
- [ ] **Step 4:** Write `docs/notes/mic-spike.md` with the decision, mimeType, and any patch. Commit: `docs: mic spike result`.

> The reviewer may need the human to click "Allow" on the macOS microphone prompt.

---

### Task 2: Package restructure + uv + config module

**Files:**
- Create: `pyproject.toml`, `lecturesum/__init__.py`, `lecturesum/paths.py`, `lecturesum/config.py`, `lecturesum/core.py`, `lecturesum/cli.py`, `lecturesum/transcribe/__init__.py`, `lecturesum/transcribe/mlx_backend.py`
- Modify: `lecture_sum.py` → shim; `install.sh` stays (replaced in Task 12)
- Move: `tests/test_lecture_sum.py` → `tests/test_core_cli.py` (import from `lecturesum.core` / `lecturesum.cli`)
- Create: `tests/test_config.py`
- Delete: `requirements.txt`, `requirements-dev.txt`

**Interfaces:**
- Produces:
  - `lecturesum.paths.home() -> Path` (creates dir), `db_path()`, `settings_path()`, `lock_path()`
  - `lecturesum.config.DEFAULTS: dict`, `load() -> dict` (defaults merged, deep for `folders`), `save(patch: dict) -> dict` (merge + atomic write via tmp + `os.replace`)
  - DEFAULTS = `{"vault_path": None, "audio_dir": str(Path("~/Music/LectureSum").expanduser()), "default_lang": "auto", "theme": "auto", "courses": [], "folders": {"lecture": "Lectures", "meeting": "Meetings", "memo": "Voice Memos"}, "whisper_rate": 0.03, "onboarded": False, "claude_model": "sonnet", "whisper_model": "mlx-community/whisper-large-v3-turbo"}`
  - `lecturesum.core`: everything from v0 except argparse/main: `fmt_ts, clean_segments, transcript_lines, sanitize_title, probe_audio(path)->(date, duration), resolve_output_dir(vault, type_, course, folders), unique_names, build_prompt, run_claude(prompt, text, model), strip_model_wrappers, frontmatter, q`, plus new `write_notes(*, vault, type_, course, title, date, duration, language, audio_path, segments, summary_md) -> (summary_path|None, transcript_path)` and `summarize(type_, title, course, date, language, transcript_text, model) -> str` (raises `SummaryError(msg)` on non-zero exit/timeout/empty).
  - `lecturesum.transcribe.get_backend() -> Backend` where Backend has `transcribe(path, model, lang) -> {"language", "segments":[{start,end,text}]}`, `model_ready(model) -> bool`, `download(model) -> None`. Non-darwin-arm64 → `raise NotImplementedError("Windows/Intel support is planned (Phase 4)")`.
  - `lecturesum.cli.main(argv=None) -> int` — v0 behavior unchanged (cache file logic may stay in cli.py), plus subcommand `app` (calls `lecturesum.desktop.run()` imported lazily; Task 11 implements it).

- [ ] **Step 1: pyproject**

```toml
[project]
name = "lecturesum"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = [
  "fastapi>=0.115", "uvicorn>=0.30", "python-multipart>=0.0.9",
  "pywebview>=5.3", "mlx-whisper>=0.4.3; sys_platform == 'darwin' and platform_machine == 'arm64'",
]
[project.scripts]
lecture-sum = "lecturesum.cli:main"
[dependency-groups]
dev = ["pytest>=8", "httpx>=0.27"]
[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"
[tool.hatch.build.targets.wheel]
packages = ["lecturesum"]
[tool.hatch.build.targets.wheel.force-include]
"prompts" = "lecturesum/prompts"
[tool.pytest.ini_options]
testpaths = ["tests"]
```
Prompts: move `prompts/` → `lecturesum/prompts/` (update `PROMPT_DIR` and drop the force-include). Install uv if missing: `brew install uv`. Run `uv sync`.

- [ ] **Step 2: `tests/test_config.py`**

```python
import json
from lecturesum import config, paths

def test_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("LECTURE_SUM_HOME", str(tmp_path))
    s = config.load()
    assert s["default_lang"] == "auto" and s["folders"]["memo"] == "Voice Memos"

def test_save_merges_and_persists(tmp_path, monkeypatch):
    monkeypatch.setenv("LECTURE_SUM_HOME", str(tmp_path))
    config.save({"folders": {"memo": "02 - Ideas"}, "theme": "dark"})
    s = config.load()
    assert s["folders"] == {"lecture": "Lectures", "meeting": "Meetings", "memo": "02 - Ideas"}
    assert json.loads(paths.settings_path().read_text())["theme"] == "dark"

def test_corrupt_file_falls_back(tmp_path, monkeypatch):
    monkeypatch.setenv("LECTURE_SUM_HOME", str(tmp_path))
    paths.settings_path().write_text("{nope")
    assert config.load()["theme"] == "auto"
```

- [ ] **Step 3:** Run `uv run pytest -q` → config tests fail.
- [ ] **Step 4:** Implement modules (move code; `cli.py` keeps v0 flow but calls `core.write_notes` / `core.summarize`). `lecture_sum.py` becomes:

```python
#!/usr/bin/env python3
import sys
from lecturesum.cli import main
if __name__ == "__main__":
    sys.exit(main())
```
- [ ] **Step 5:** `uv run pytest -q` → all pass (17 existing + 3 new). `uv run lecture-sum --help` works.
- [ ] **Step 6:** Commit `refactor: lecturesum package, uv, settings.json config`.

---

### Task 3: Database

**Files:** Create `lecturesum/db.py`, `tests/test_db.py`

**Interfaces:**
- Consumes: `paths.db_path()`
- Produces:

```python
STATUSES = ("recording", "queued", "transcribing", "summarizing", "done", "error", "interrupted")

@dataclass
class Job:
    id: str; title: str; type: str; course: str | None; lang: str; status: str
    progress: float; error: str | None; audio_path: str | None; duration: float
    created_at: str; language: str | None; segments: list | None; summary_md: str | None
    note_path: str | None; transcript_note_path: str | None; mime: str | None

class DB:
    def __init__(self, path: Path): ...           # check_same_thread=False + threading.Lock, WAL
    def create_job(self, *, title, type, course, lang, audio_path, status="queued", duration=0.0, mime=None) -> Job
    def get(self, job_id) -> Job | None
    def list(self, *, type=None, course=None, limit=50) -> list[Job]   # newest first
    def update(self, job_id, **fields) -> Job                           # segments serialized as JSON
    def delete(self, job_id) -> None                                    # also pins + peaks
    def next_queued(self) -> Job | None                                 # oldest queued
    def recover(self) -> None   # transcribing/summarizing -> queued (progress 0); recording -> interrupted
    def add_pin(self, job_id, t_seconds: float, label: str = "") -> None
    def pins(self, job_id) -> list[dict]                                 # [{"t":..., "label":...}] sorted
    def set_peaks(self, job_id, peaks: list[float]) -> None
    def get_peaks(self, job_id) -> list[float] | None
```
IDs: `uuid.uuid4().hex[:12]`; `created_at` ISO local time.

- [ ] **Step 1: tests**

```python
from lecturesum.db import DB

def mk(tmp_path):
    return DB(tmp_path / "t.db")

def test_create_get_list(tmp_path):
    db = mk(tmp_path)
    a = db.create_job(title="A", type="lecture", course="CS101", lang="auto", audio_path="/x/a.m4a")
    b = db.create_job(title="B", type="memo", course=None, lang="en", audio_path="/x/b.m4a")
    assert db.get(a.id).title == "A"
    assert [j.id for j in db.list()] == [b.id, a.id]
    assert [j.id for j in db.list(type="memo")] == [b.id]
    assert [j.id for j in db.list(course="CS101")] == [a.id]

def test_update_segments_roundtrip(tmp_path):
    db = mk(tmp_path)
    j = db.create_job(title="A", type="lecture", course=None, lang="auto", audio_path=None)
    db.update(j.id, segments=[{"start": 0, "end": 1, "text": "hi"}], status="done", progress=1.0)
    g = db.get(j.id)
    assert g.segments[0]["text"] == "hi" and g.status == "done"

def test_next_queued_is_oldest(tmp_path):
    db = mk(tmp_path)
    a = db.create_job(title="A", type="lecture", course=None, lang="auto", audio_path=None)
    db.create_job(title="B", type="lecture", course=None, lang="auto", audio_path=None)
    assert db.next_queued().id == a.id

def test_recover(tmp_path):
    db = mk(tmp_path)
    t = db.create_job(title="T", type="lecture", course=None, lang="auto", audio_path=None, status="transcribing")
    r = db.create_job(title="R", type="lecture", course=None, lang="auto", audio_path=None, status="recording")
    db.recover()
    assert db.get(t.id).status == "queued" and db.get(r.id).status == "interrupted"

def test_pins_and_peaks_and_delete(tmp_path):
    db = mk(tmp_path)
    j = db.create_job(title="A", type="lecture", course=None, lang="auto", audio_path=None)
    db.add_pin(j.id, 30.5, "สำคัญ"); db.add_pin(j.id, 10.0)
    assert [p["t"] for p in db.pins(j.id)] == [10.0, 30.5]
    db.set_peaks(j.id, [0.1, 0.9]); assert db.get_peaks(j.id) == [0.1, 0.9]
    db.delete(j.id)
    assert db.get(j.id) is None and db.pins(j.id) == []

def test_update_rejects_bad_status(tmp_path):
    import pytest
    db = mk(tmp_path)
    j = db.create_job(title="A", type="lecture", course=None, lang="auto", audio_path=None)
    with pytest.raises(ValueError):
        db.update(j.id, status="weird")
```
- [ ] **Step 2:** run → fail. **Step 3:** implement (tables `jobs`, `pins(job_id, t, label)`, `peaks(job_id PRIMARY KEY, data TEXT)`). **Step 4:** run → pass. **Step 5:** commit `feat: sqlite job store`.

---

### Task 4: Storage (audio dir + SSD awareness)

**Files:** Create `lecturesum/storage.py`, `tests/test_storage.py`

**Interfaces:**
- Produces:

```python
@dataclass
class StorageStatus:
    path: str; available: bool; volume_name: str | None; free_bytes: int; used_bytes: int
    def to_dict(self) -> dict

def status(audio_dir: str) -> StorageStatus
    # available = parent volume mounted and dir exists-or-creatable; for /Volumes/<X>/... require /Volumes/<X> to exist
    # volume_name = "<X>" for /Volumes/<X>/..., else "Macintosh HD"; used_bytes = sum of files under audio_dir (cache 60 s)
def allocate(audio_dir: str, job_id: str, ext: str) -> Path          # <audio_dir>/<YYYY-MM>/<job_id>.<ext>, mkdir parents
def import_file(src: Path, audio_dir: str, job_id: str) -> Path      # shutil.copy2; raises StorageUnavailable
def is_reachable(path: str | None) -> bool                            # file exists
def move_all(paths: list[str], new_dir: str, on_progress) -> dict[str, str]  # old->new, keeps YYYY-MM layout
class StorageUnavailable(Exception)
```

- [ ] **Step 1: tests**

```python
from pathlib import Path
import pytest
from lecturesum import storage

def test_status_local_dir(tmp_path):
    d = tmp_path / "audio"
    s = storage.status(str(d))
    assert s.available and s.free_bytes > 0

def test_status_missing_volume():
    s = storage.status("/Volumes/__definitely_not_here__/LectureSum")
    assert not s.available and s.volume_name == "__definitely_not_here__"

def test_allocate_layout(tmp_path):
    p = storage.allocate(str(tmp_path), "abc", "m4a")
    assert p.parent.parent == tmp_path and p.name == "abc.m4a" and p.parent.exists()

def test_import_copies(tmp_path):
    src = tmp_path / "in.m4a"; src.write_bytes(b"123")
    dst = storage.import_file(src, str(tmp_path / "a"), "j1")
    assert dst.read_bytes() == b"123" and src.exists()

def test_import_unavailable_raises(tmp_path):
    src = tmp_path / "in.m4a"; src.write_bytes(b"1")
    with pytest.raises(storage.StorageUnavailable):
        storage.import_file(src, "/Volumes/__nope__/x", "j1")

def test_move_all(tmp_path):
    a = storage.allocate(str(tmp_path / "old"), "j1", "m4a"); a.write_bytes(b"x")
    seen = []
    m = storage.move_all([str(a)], str(tmp_path / "new"), seen.append)
    new = Path(m[str(a)])
    assert new.read_bytes() == b"x" and not a.exists() and new.parent.name == a.parent.name and seen
```
- [ ] **Step 2–4:** fail → implement (`shutil.disk_usage` on nearest existing ancestor) → pass. **Step 5:** commit `feat: audio storage with external-volume awareness`.

---

### Task 5: Worker + events + health

**Files:** Create `lecturesum/events.py`, `lecturesum/worker.py`, `lecturesum/health.py`, `tests/test_worker.py`

**Interfaces:**
- Consumes: `DB`, `config.load/save`, `core.probe_audio/clean_segments/transcript_lines/summarize/write_notes`, `transcribe.get_backend()`, `storage.is_reachable`
- Produces:

```python
# events.py
def bump() -> None; def version() -> int          # thread-safe monotonic counter

# worker.py
class Worker:
    def __init__(self, db: DB, *, backend=None, summarize=None, write_notes=None, poll=1.0)
    # backend=None -> resolved lazily via transcribe.get_backend() on first transcribe (so tests/servers can pass None)
    # summarize=None -> core.summarize; write_notes=None -> core.write_notes (looked up at call time so monkeypatching works)
    # ALWAYS call summarize with keyword args: summarize(type_=, title=, course=, date=, language=, transcript_text=, model=)
    def start(self) -> None          # daemon thread; calls db.recover() first
    def stop(self) -> None
    def wake(self) -> None           # threading.Event set
    def process(self, job: Job) -> None   # one job, synchronous (tests call this directly)
    def retry(self, job_id: str) -> None  # error/interrupted/done -> queued; keeps segments
# process(): if job.segments is None: require reachable audio (else status=error "ไฟล์เสียงไม่พร้อม (SSD ไม่ได้เสียบ?)");
#   status=transcribing, progress ticker thread updates progress = min(.99, elapsed/(duration*whisper_rate)) every 2 s;
#   segments = clean_segments(backend.transcribe(...)["segments"]); save segments+language; update whisper_rate in config (elapsed/duration).
# then status=summarizing; summary = summarize(...) ; SummaryError -> status=error, error=msg (segments kept).
# then if vault_path set: write_notes(...) -> note paths; status=done progress=1.0. Every db.update calls events.bump().
# meta needed by core: date from probe_audio (fallback today), duration (store on job if 0).

# health.py
def claude_status(refresh=False) -> dict   # {"installed": bool, "ok": bool, "detail": str}; runs
    # `claude -p --model haiku --tools "" --no-session-persistence "reply with: ok"` timeout 90 s; cached 10 min
def model_status(model: str) -> dict       # {"ready": bool, "downloading": bool, "error": str|None}
def start_model_download(model: str) -> None   # background thread -> backend.download
```

- [ ] **Step 1: tests** (fake backend + fake summarize)

```python
import pytest
from lecturesum.db import DB
from lecturesum.worker import Worker
from lecturesum import core, config, events

class FakeBackend:
    def __init__(self): self.calls = 0
    def transcribe(self, path, model, lang):
        self.calls += 1
        return {"language": "en", "segments": [{"start": 0, "end": 2, "text": "hello"}, {"start": 2, "end": 3, "text": "."}]}

@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("LECTURE_SUM_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(core, "probe_audio", lambda p: ("2026-01-05", 60.0))
    audio = tmp_path / "a.m4a"; audio.write_bytes(b"x")
    return DB(tmp_path / "t.db"), audio, tmp_path

def test_happy_path_writes_notes(env):
    db, audio, tmp = env
    vault = tmp / "vault"; vault.mkdir(); config.save({"vault_path": str(vault)})
    j = db.create_job(title="L1", type="lecture", course=None, lang="auto", audio_path=str(audio))
    w = Worker(db, backend=FakeBackend(), summarize=lambda **k: "# L1\nbody")
    v0 = events.version()
    w.process(db.get(j.id))
    g = db.get(j.id)
    assert g.status == "done" and g.summary_md.startswith("# L1") and g.language == "en"
    assert [s["text"] for s in g.segments] == ["hello"]
    assert g.note_path and g.transcript_note_path and events.version() > v0

def test_no_vault_still_done(env):
    db, audio, _ = env
    j = db.create_job(title="L1", type="memo", course=None, lang="auto", audio_path=str(audio))
    Worker(db, backend=FakeBackend(), summarize=lambda **k: "# x").process(db.get(j.id))
    g = db.get(j.id); assert g.status == "done" and g.note_path is None

def test_summary_error_then_retry_skips_transcribe(env):
    db, audio, _ = env
    j = db.create_job(title="L1", type="lecture", course=None, lang="auto", audio_path=str(audio))
    be = FakeBackend()
    def boom(**k): raise core.SummaryError("claude failed")
    w = Worker(db, backend=be, summarize=boom); w.process(db.get(j.id))
    assert db.get(j.id).status == "error" and "claude failed" in db.get(j.id).error
    w2 = Worker(db, backend=be, summarize=lambda **k: "# ok")
    w2.retry(j.id); w2.process(db.get(j.id))
    assert db.get(j.id).status == "done" and be.calls == 1

def test_missing_audio_errors(env):
    db, _, tmp = env
    j = db.create_job(title="L1", type="lecture", course=None, lang="auto", audio_path=str(tmp / "gone.m4a"))
    Worker(db, backend=FakeBackend(), summarize=lambda **k: "#").process(db.get(j.id))
    assert db.get(j.id).status == "error" and "SSD" in db.get(j.id).error

def test_whisper_rate_updated(env):
    db, audio, _ = env
    j = db.create_job(title="L1", type="lecture", course=None, lang="auto", audio_path=str(audio))
    Worker(db, backend=FakeBackend(), summarize=lambda **k: "#").process(db.get(j.id))
    assert config.load()["whisper_rate"] != 0.03
```
- [ ] **Step 2–4:** fail → implement → pass. **Step 5:** commit `feat: job worker, events, health checks`.

---

### Task 6: HTTP API (jobs, settings, status, audio, peaks, SSE)

**Files:** Create `lecturesum/server.py`, `lecturesum/peaks.py`, `tests/test_server.py`

**Interfaces:**
- Consumes: Tasks 2–5.
- Produces: `create_app(db: DB, worker: Worker, *, web_dir: Path | None = None) -> FastAPI` (mounts `web/` at `/` when given). Routes exactly as spec §7 except recording routes (Task 7). Job JSON = `asdict(job)` minus `segments`, plus `audio_reachable: bool`, `pins: list` and — only on `GET /api/jobs/{id}` — `segments`.
  - `POST /api/jobs` multipart fields: `file`, `title?`, `type` (default lecture), `course?`, `lang` (default from settings). Validates with `core.probe_audio` duration > 0 else 422 `{"detail":"อ่านไฟล์เสียงไม่ได้"}`. Storage unavailable → 409 `{"detail":"ที่เก็บเสียงไม่พร้อม","storage":{...}}`. Upload is streamed to a temp file, then `storage.import_file`.
  - `PATCH /api/jobs/{id}` accepts `title, course, type, lang`.
  - `DELETE /api/jobs/{id}?delete_audio=1` optional.
  - `GET /api/jobs/{id}/audio` → `FileResponse` (must answer `Range` with 206); 404 if unreachable.
  - `GET /api/jobs/{id}/peaks` → `{"peaks":[…600 floats 0..1], "duration":…}`; computed by `peaks.compute(path, n=600)` and cached in DB.
  - `GET /api/status` → `{"version", "claude": health.claude_status(), "model": health.model_status(...), "storage": storage.status(audio_dir).to_dict(), "settings_onboarded": bool}`
  - `POST /api/model/download` → starts download. `POST /api/claude/check` → refresh.
  - `GET/PUT /api/settings` (PUT body = partial dict → `config.save`; if `audio_dir` changes and body has `"move_existing": true`, run `storage.move_all` in a thread and update job paths).
  - `GET /api/courses/suggest` → subfolder names of `<vault>/<folders.lecture>` (empty list if no vault).
  - `GET /api/events` → `text/event-stream`; loop every 0.5 s, emit `data: {"v": events.version(), "storage": {...}}\n\n` when version or storage availability changed; heartbeat comment every 15 s.
- `peaks.compute(path, n) -> list[float]`: `ffmpeg -v error -i <path> -ac 1 -ar 200 -f s16le -` read stdout into `array("h")`, bucket max-abs, normalize by global max.

- [ ] **Step 1: tests** (TestClient; worker started? No — pass a Worker but never `start()`; call `worker.process` manually)

```python
import io, wave, struct, pytest
from fastapi.testclient import TestClient
from lecturesum import core, config
from lecturesum.db import DB
from lecturesum.worker import Worker
from lecturesum.server import create_app

def wav_bytes(seconds=1.0, rate=8000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", (i % 200) * 50) for i in range(int(rate * seconds))))
    return buf.getvalue()

@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("LECTURE_SUM_HOME", str(tmp_path / "home"))
    config.save({"audio_dir": str(tmp_path / "audio")})
    db = DB(tmp_path / "t.db")
    w = Worker(db, backend=None, summarize=lambda **k: "# s")
    return TestClient(create_app(db, w)), db

def test_import_and_get(client):
    c, db = client
    r = c.post("/api/jobs", files={"file": ("lec.wav", wav_bytes(), "audio/wav")}, data={"type": "lecture", "course": "CS101"})
    assert r.status_code == 200, r.text
    j = r.json(); assert j["title"] == "lec" and j["status"] == "queued" and j["audio_reachable"]
    assert c.get(f"/api/jobs/{j['id']}").json()["course"] == "CS101"
    assert len(c.get("/api/jobs").json()) == 1

def test_import_garbage_422(client):
    c, _ = client
    r = c.post("/api/jobs", files={"file": ("x.m4a", b"not audio", "audio/mp4")})
    assert r.status_code == 422

def test_import_storage_missing_409(client):
    c, _ = client
    c.put("/api/settings", json={"audio_dir": "/Volumes/__nope__/LS"})
    r = c.post("/api/jobs", files={"file": ("lec.wav", wav_bytes(), "audio/wav")})
    assert r.status_code == 409 and r.json()["storage"]["available"] is False

def test_audio_range_and_peaks(client):
    c, _ = client
    j = c.post("/api/jobs", files={"file": ("lec.wav", wav_bytes(2), "audio/wav")}).json()
    r = c.get(f"/api/jobs/{j['id']}/audio", headers={"Range": "bytes=0-99"})
    assert r.status_code == 206 and len(r.content) == 100
    p = c.get(f"/api/jobs/{j['id']}/peaks").json()
    assert len(p["peaks"]) == 600 and max(p["peaks"]) == pytest.approx(1.0)

def test_patch_delete_retry(client):
    c, db = client
    j = c.post("/api/jobs", files={"file": ("lec.wav", wav_bytes(), "audio/wav")}).json()
    assert c.patch(f"/api/jobs/{j['id']}", json={"title": "New"}).json()["title"] == "New"
    db.update(j["id"], status="error", error="x")
    assert c.post(f"/api/jobs/{j['id']}/retry").json()["status"] == "queued"
    assert c.delete(f"/api/jobs/{j['id']}?delete_audio=1").status_code == 200
    assert c.get(f"/api/jobs/{j['id']}").status_code == 404

def test_settings_roundtrip_and_suggest(client, tmp_path):
    c, _ = client
    vault = tmp_path / "v"; (vault / "Lectures" / "CS101 Circuits").mkdir(parents=True)
    c.put("/api/settings", json={"vault_path": str(vault)})
    assert c.get("/api/settings").json()["vault_path"] == str(vault)
    assert c.get("/api/courses/suggest").json() == ["CS101 Circuits"]

def test_status_shape(client, monkeypatch):
    from lecturesum import health
    monkeypatch.setattr(health, "claude_status", lambda refresh=False: {"installed": True, "ok": True, "detail": ""})
    monkeypatch.setattr(health, "model_status", lambda m: {"ready": True, "downloading": False, "error": None})
    s = client[0].get("/api/status").json()
    assert s["claude"]["ok"] and s["model"]["ready"] and "available" in s["storage"]
```
- [ ] **Step 2–4:** fail → implement → pass. **Step 5:** commit `feat: HTTP API for jobs, settings, audio, peaks, SSE`.

---

### Task 7: Recording API

**Files:** Create `lecturesum/recording.py`, `tests/test_recording.py`; Modify `lecturesum/server.py` (include router)

**Interfaces:**
- Produces: `router(db, worker) -> APIRouter` with:
  - `POST /api/recordings` JSON `{title?, type, course?, lang?, mime}` → creates job `status="recording"`, file `storage.allocate(audio_dir, id, ext)` where ext = `webm` if `"webm" in mime` else `m4a`; starts `caffeinate -di` (one shared process, refcounted); returns job JSON. Storage unavailable → 409 like Task 6.
  - `POST /api/recordings/{id}/chunk?seq=N` raw body → append iff `N == next_seq` (stored in memory dict + recomputed as 0 when absent); `N < next_seq` → 200 `{"skipped": true}` (duplicate); `N > next_seq` → 409 `{"expected": next_seq}`. Job must be `recording` else 409.
  - `POST /api/recordings/{id}/pin` JSON `{t, label?}` → `db.add_pin`.
  - `POST /api/recordings/{id}/stop` → duration via `core.probe_audio`; if duration < 1 s → delete job + file, 200 `{"discarded": true}`; else status `queued`, `worker.wake()`, release caffeinate.
  - `POST /api/jobs/{id}/resume` for `interrupted` → same as stop.
  - Disk full (`OSError` ENOSPC) on append → stop as above, response 507 `{"detail": "ดิสก์เต็ม — เก็บส่วนที่อัดได้แล้ว"}`.

- [ ] **Step 1: tests**

```python
import pytest
from fastapi.testclient import TestClient
from lecturesum import config, core, recording
from lecturesum.db import DB
from lecturesum.worker import Worker
from lecturesum.server import create_app

@pytest.fixture
def c(tmp_path, monkeypatch):
    monkeypatch.setenv("LECTURE_SUM_HOME", str(tmp_path / "home"))
    config.save({"audio_dir": str(tmp_path / "audio")})
    monkeypatch.setattr(recording, "start_caffeinate", lambda: None)
    monkeypatch.setattr(recording, "stop_caffeinate", lambda: None)
    db = DB(tmp_path / "t.db")
    return TestClient(create_app(db, Worker(db, backend=None))), db

def test_chunks_in_order_dupe_and_gap(c, monkeypatch):
    client, db = c
    j = client.post("/api/recordings", json={"type": "lecture", "mime": "audio/mp4"}).json()
    assert j["status"] == "recording" and j["audio_path"].endswith(".m4a")
    assert client.post(f"/api/recordings/{j['id']}/chunk?seq=0", content=b"AA").status_code == 200
    assert client.post(f"/api/recordings/{j['id']}/chunk?seq=0", content=b"AA").json()["skipped"]
    assert client.post(f"/api/recordings/{j['id']}/chunk?seq=2", content=b"CC").status_code == 409
    client.post(f"/api/recordings/{j['id']}/chunk?seq=1", content=b"BB")
    assert open(j["audio_path"], "rb").read() == b"AABB"

def test_pin_and_stop_queues(c, monkeypatch):
    client, db = c
    monkeypatch.setattr(core, "probe_audio", lambda p: ("2026-01-05", 42.0))
    j = client.post("/api/recordings", json={"type": "lecture", "mime": "audio/webm"}).json()
    client.post(f"/api/recordings/{j['id']}/chunk?seq=0", content=b"x")
    client.post(f"/api/recordings/{j['id']}/pin", json={"t": 12.5, "label": "สำคัญ"})
    r = client.post(f"/api/recordings/{j['id']}/stop").json()
    assert r["status"] == "queued" and r["duration"] == 42.0 and db.pins(j["id"])[0]["t"] == 12.5

def test_stop_too_short_discards(c, monkeypatch):
    client, db = c
    monkeypatch.setattr(core, "probe_audio", lambda p: ("2026-01-05", 0.3))
    j = client.post("/api/recordings", json={"type": "memo", "mime": "audio/mp4"}).json()
    assert client.post(f"/api/recordings/{j['id']}/stop").json()["discarded"]
    assert db.get(j["id"]) is None

def test_chunk_after_stop_409(c, monkeypatch):
    client, _ = c
    monkeypatch.setattr(core, "probe_audio", lambda p: ("2026-01-05", 5.0))
    j = client.post("/api/recordings", json={"type": "memo", "mime": "audio/mp4"}).json()
    client.post(f"/api/recordings/{j['id']}/stop")
    assert client.post(f"/api/recordings/{j['id']}/chunk?seq=0", content=b"x").status_code == 409
```
- [ ] **Step 2–4:** fail → implement → pass. **Step 5:** commit `feat: chunked recording API with caffeinate`.

---

### Task 8: Frontend shell + home dashboard

**Files:** Create `lecturesum/web/index.html`, `web/app.css`, `web/app.js`, `web/views/home.js`, `web/api.js`, `web/icons.js`

**Visual source of truth:** `docs/design/mockup-v3.html` — copy its CSS tokens (light + dark under `:root[data-theme=dark]`, plus `@media (prefers-color-scheme: dark)` applied when theme is `auto`), glass window, sidebar, cards, pills, buttons. The page itself is the window content (no fake traffic lights; real window has them) — leave 52 px top padding in the sidebar for native traffic lights (pywebview window uses a hidden-inset title bar in Task 11; in a normal browser tab this padding is harmless).

**Interfaces:**
- `api.js` exports `api.get(path)`, `api.post(path, body|FormData)`, `api.put`, `api.patch`, `api.del`, `api.events(onChange)` (EventSource on `/api/events`, reconnect with backoff). Errors throw `{status, detail}`.
- `app.js`: hash router — `#/` home, `#/history`, `#/job/<id>`, `#/settings`, `#/welcome`; on load `GET /api/status` → if `!settings_onboarded` go to `#/welcome`. Theme: read `settings.theme`, set `document.documentElement.dataset.theme` (`auto` → follow media query live). Sidebar renders: logo, หน้าแรก, ประวัติทั้งหมด, (กำหนดส่ง + ทวนสอบ disabled with badge "เร็วๆ นี้"), วิชา list from `settings.courses` (click → `#/history?course=`), storage box (from status/SSE: name, available dot green/orange, used/free), ตั้งค่า, theme switch (☀︎/☾/auto cycles and `PUT /api/settings {theme}`).
- `views/home.js` `renderHome(el, state)`: search bar (disabled placeholder "เร็วๆ นี้ ⌘K"), Obsidian status button (✓ when vault set, else "ตั้งค่า Obsidian" → settings), hero cards: (1) drop zone + "เลือกไฟล์…" (`<input type=file accept="audio/*,.m4a,.mp3,.wav">`; drag-over highlight; on file → small sheet with ประเภท/วิชา (datalist from courses + `/api/courses/suggest`)/ชื่อ/ภาษา → `POST /api/jobs` with FormData + upload progress via XHR), (2) record card (big red button, timer, live wave; wiring in Task 10 — here render idle state and call `window.LS.startRecording()` stub), (3) "กำลังทำ" card: queued/transcribing/summarizing jobs with progress bars, empty state "ไม่มีงานค้าง ✨". Recent list (8 newest) with icon by type (🎓/👥/💡 on colored tile), meta (date · duration), status pill: `✓ เสร็จ`, spinner `ถอดเสียง 45%`, `กำลังสรุป…`, `รอคิว`, `💾 SSD ไม่ได้เสียบ` (done/any job with `audio_reachable=false`), `✕ สรุปไม่สำเร็จ · ลองใหม่` (click → retry). Rows click → `#/job/<id>`. Re-render on SSE change (debounced 200 ms).
- Banner at top of main when `status.claude.ok === false`: "ยังเชื่อม Claude ไม่ได้ — ติดตั้ง Claude Code แล้วล็อกอิน (`claude`) จากนั้นกด ตรวจอีกครั้ง".

- [ ] **Step 1:** Serve for dev: add `lecturesum/devserver.py` (`uv run python -m lecturesum.devserver` → real DB in `LECTURE_SUM_HOME`, worker started, mounts web, prints URL).
- [ ] **Step 2:** Implement files.
- [ ] **Step 3: Verify manually** — start devserver with a tmp `LECTURE_SUM_HOME` and `onboarded: true`, import a short wav via the UI, watch status update; screenshot light + dark; compare with mockup (layout, colors, radii). Check 1000 px and 720 px widths (sidebar collapses at 720).
- [ ] **Step 4:** `uv run pytest -q` still passes. Commit `feat: glass dashboard home UI`.

---

### Task 9: Lecture page (player, click-to-play, synced transcript)

**Files:** Create `web/views/job.js`, `web/player.js`, `web/markdown.js`, `web/vendor/marked.min.js` (download `marked@12.0.2` from `https://cdn.jsdelivr.net/npm/marked@12.0.2/marked.min.js` and commit it)

**Interfaces:**
- `markdown.js` `renderSummary(md, onSeek) -> HTMLElement`: `marked.parse(md)` → container; walk text nodes and replace every `\[?(\d+:\d{2}:\d{2})\]?` with `<button class="ts" data-t="<seconds>">▶ H:MM:SS</button>`; one delegated click → `onSeek(seconds)`. Escape HTML: run `marked` with `{mangle:false, headerIds:false}` and sanitize by removing `<script>`, `on*=` attributes, `javascript:` URLs (small sanitizer function; transcript text is untrusted).
- `player.js` `createPlayer(el, {src, peaks, duration, pins, onTime}) -> {seek(t), play(), pause(), destroy()}`: `<audio preload="metadata">`, canvas waveform (devicePixelRatio aware, played part in accent gradient, rest muted), click/drag on canvas to seek, orange pin markers with tooltip, play/pause button, time labels, speed button cycling 1×/1.25×/1.5×/2×, keyboard: Space play/pause, ←/→ 5 s (only when focus not in input). `onTime(t)` fires on `timeupdate`.
- `views/job.js` `renderJob(el, id)`: header (breadcrumb `<course> › Lectures` or type name, title editable inline → PATCH, chips date/duration/language/pins count), buttons "↗ เปิดใน Obsidian" (`obsidian://open?path=<encodeURIComponent(note_path)>`, hidden if none), "⟳ สรุปใหม่" (retry, confirm), "🗑 ลบ" (confirm dialog with checkbox "ลบไฟล์เสียงด้วย"). Tabs: สรุป | ถาม AI (disabled "เร็วๆ นี้") | Flashcard (disabled) | Transcript. Layout like mockup screen ②: left = summary (or progress state while processing: step indicator ถอดเสียง → สรุป → บันทึก with %), right = transcript list (`[H:MM:SS] text` rows); player docked at bottom. Transcript sync: binary search segment by current time → add `.now`, `scrollIntoView({block:"center", behavior:"smooth"})` unless user scrolled within last 4 s (then show floating "กลับไปตำแหน่งที่เล่น" pill). Clicking a transcript row seeks. If `audio_reachable=false`: player replaced by a notice "💾 ไฟล์เสียงอยู่บน <volume> ซึ่งไม่ได้เสียบ — อ่านสรุปได้ตามปกติ". Error state: show `job.error` + ลองใหม่.

- [ ] **Step 1:** Implement.
- [ ] **Step 2: Verify manually** with a job produced from a real short clip (import a 1–2 min clip through devserver with real worker): timestamps in summary seek correctly, transcript highlight follows, speed works, pins render (add one via API), SSD-missing notice (temporarily set job audio_path to a missing path via sqlite).
- [ ] **Step 3:** Commit `feat: lecture page with waveform player and synced transcript`.

---

### Task 10: Recording UI, settings page, welcome flow

**Files:** Create `web/recorder.js`, `web/views/settings.js`, `web/views/welcome.js`, `web/views/history.js`; Modify `web/views/home.js`, `web/app.js`

**Interfaces:**
- `recorder.js` `createRecorder({onLevel, onTime, onState}) -> {start(meta), stop(), pin(label?)}`: picks `MediaRecorder.isTypeSupported` from `["audio/mp4", "audio/webm;codecs=opus", "audio/webm"]`; `POST /api/recordings {mime, …meta}`; `recorder.start(10000)`; each `dataavailable` → queue upload `POST /chunk?seq=n` with retry (exponential backoff, keep order, max queue 30 chunks in memory; show warning if backlog > 3); level meter via `AudioContext` `AnalyserNode`; `navigator.wakeLock?.request("screen")` best effort; `stop()` waits for queue drain (timeout 20 s) then `POST /stop`; on `beforeunload` while recording → confirm.
- If `docs/notes/mic-spike.md` says `browser`: record card button calls `window.pywebview.api.open_in_browser("/#/record")` when running inside pywebview (detect `window.pywebview`), and the full recorder runs in the browser tab at `#/record`; otherwise record inline.
- Home record card: idle → button starts recording after a mini form (ประเภท, วิชา, ชื่อ default "บันทึก <date time>"); recording → pulse ring, timer, live wave, buttons "📌 ปักหมุด" (⌘B) and "⏹ หยุด" (⌘R toggles). Global shortcuts ⌘R / ⌘B registered in app.js.
- Interrupted jobs show pill "อัดค้าง · ประมวลผลส่วนที่อัดได้" → `POST /api/jobs/{id}/resume`.
- `views/settings.js`: sections — Obsidian vault (path + "เลือก…" via `window.pywebview?.api.pick_folder()`; fallback text input), โฟลเดอร์ปลายทาง (lecture/meeting/memo inputs), ที่เก็บเสียง (path + เลือก… + current storage status; on change ask "ย้ายไฟล์เสียงเดิมไปด้วยไหม?" → `move_existing`), ภาษาเริ่มต้น (auto/en/th), ธีม (segmented), วิชา (list with name + color swatch from 8 preset colors, add/remove; "แนะนำจาก vault" chips from `/api/courses/suggest`), Claude (status + ตรวจอีกครั้ง), โมเดลถอดเสียง (ready / ดาวน์โหลด), เวอร์ชัน.
- `views/welcome.js`: 3 steps with progress dots — (1) เลือก Obsidian vault (ข้ามได้) + folder mapping preset buttons "มาตรฐาน" (Lectures/Meetings/Voice Memos) / "PARA" (04 - Resources / 01 - Projects/Meetings / 02 - Ideas), (2) ที่เก็บเสียง (default shown, เลือก… for SSD), (3) ตรวจความพร้อม: Claude check + model download progress (poll `/api/status` every 2 s); finish → `PUT /api/settings {onboarded:true}` → `#/`.
- `views/history.js`: all jobs, filter chips by type and course, same row component as home (export a shared `jobRow(job)` from `home.js`).

- [ ] **Step 1:** Implement.
- [ ] **Step 2: Verify manually** in Chrome against devserver: record 20 s with a pin, stop → job processes; kill the tab mid-recording → restart devserver → job shows interrupted → resume works; settings save/reload; welcome flow with a fresh `LECTURE_SUM_HOME`.
- [ ] **Step 3:** Commit `feat: recording UI, settings, onboarding, history`.

---

### Task 11: Desktop shell (pywebview)

**Files:** Create `lecturesum/desktop.py`, `tests/test_desktop.py`; Modify `lecturesum/cli.py` (`app` subcommand)

**Interfaces:**
- `desktop.run() -> int`: `paths.home()`; single instance via `fcntl.flock` on `lock_path()` — if locked, read port from `home()/app.port` and open `http://127.0.0.1:<port>/` with `open` command (or bring window front by `osascript -e 'tell application "Lecture Sum" to activate'`), return 0. Else: free port (`socket.bind(("127.0.0.1", 0))`), write `app.port`, `db = DB(paths.db_path())`, `worker = Worker(db); worker.start()`, `app = create_app(db, worker, web_dir=<pkg>/web)` (+ recording router), uvicorn in daemon thread, wait until `/api/status` answers (≤10 s), then `webview.create_window("Lecture Sum", url, width=1280, height=820, min_size=(900, 620), vibrancy=True, background_color="#0d0b16", js_api=Api(window_ref))` and `webview.start(debug=os.environ.get("LECTURE_SUM_DEBUG") == "1")`. On window `closing` event: if any job in transcribing/summarizing/recording → `window.create_confirmation_dialog("ปิดแอป?", "มีงานกำลังทำอยู่ งานจะกลับเข้าคิวตอนเปิดครั้งหน้า")`; return False to cancel.
- `class Api: pick_folder(self) -> str | None` (pywebview folder dialog: `webview.FileDialog.FOLDER` if present else `webview.FOLDER_DIALOG`), `open_in_browser(self, path: str) -> None`, `reveal(self, path: str) -> None` (`open -R`).
- If the spike patch from Task 1 is needed for webview mic, apply it here (module-level, guarded by `sys.platform == "darwin"`).

- [ ] **Step 1: tests** (no GUI)

```python
from lecturesum import desktop

def test_free_port_is_int():
    p = desktop.free_port(); assert isinstance(p, int) and 1024 < p < 65536

def test_single_instance_lock(tmp_path, monkeypatch):
    monkeypatch.setenv("LECTURE_SUM_HOME", str(tmp_path))
    a = desktop.acquire_lock(); assert a is not None
    assert desktop.acquire_lock() is None
    desktop.release_lock(a)
    b = desktop.acquire_lock(); assert b is not None; desktop.release_lock(b)
```
- [ ] **Step 2–4:** fail → implement → pass.
- [ ] **Step 5: Verify manually:** `uv run lecture-sum app` opens the window, UI loads, second launch focuses/opens existing, folder picker works, closing with a running job asks.
- [ ] **Step 6:** Commit `feat: desktop window via pywebview`.

---

### Task 12: Icon, .app bundle, installer, README

**Files:** Create `packaging/make_icon.py`, `packaging/build_app.sh`, `packaging/Info.plist.in`; Replace `install.sh`; Rewrite `README.md`; Create `tests/test_icon.py`

**Interfaces:**
- `make_icon.py <out.png> [size=1024]`: pure-Python PNG (zlib + struct): rounded-square (radius 22.5%) with purple→blue diagonal gradient `#8b5cf6 → #3b82f6`, five white rounded vertical bars (heights 30/55/80/55/30 % of 60 % box) centered — matches sidebar logo.
- `build_app.sh <app_root> <dest_dir>`: makes `<dest>/Lecture Sum.app/Contents/{MacOS/LectureSum, Resources/AppIcon.icns, Info.plist}`; icns via `sips -z` to 16…1024 into `AppIcon.iconset` then `iconutil -c icns`; `MacOS/LectureSum` = bash `exec "<app_root>/.venv/bin/lecture-sum" app`; Info.plist: `CFBundleName=Lecture Sum`, `CFBundleIdentifier=dev.lecturesum.app`, `CFBundleExecutable=LectureSum`, `CFBundleIconFile=AppIcon`, `LSMinimumSystemVersion=13.0`, `NSMicrophoneUsageDescription=Lecture Sum ใช้ไมค์เพื่ออัดเสียงคลาสและประชุม`, `NSHighResolutionCapable=true`. Ad-hoc sign: `codesign --force --deep -s - "<app>"`.
- `install.sh` (bash, `set -euo pipefail`, idempotent; env `LECTURE_SUM_PREFIX` overrides install root for testing; `--uninstall` removes app root, `.app`, `~/.local/bin/lecture-sum` but keeps data and audio, and says so):
  1. `uname -s` = Darwin and `uname -m` = arm64 else print Thai message and exit 1.
  2. ffmpeg: `command -v ffmpeg` || (`command -v brew` && `brew install ffmpeg`) || print how to install Homebrew, exit 1.
  3. uv: `command -v uv` || `curl -LsSf https://astral.sh/uv/install.sh | sh` then `export PATH="$HOME/.local/bin:$PATH"`.
  4. `APP_ROOT=${LECTURE_SUM_PREFIX:-$HOME/Library/Application Support/LectureSum}/app`; if `.git` exists → `git -C "$APP_ROOT" pull --ff-only` else `git clone --depth 1 https://github.com/Iliketoeatsalmon/lecture-sum.git "$APP_ROOT"` (env `LECTURE_SUM_REPO` overrides URL — used for local testing with `file://`).
  5. `uv sync --project "$APP_ROOT" --no-dev` (creates `$APP_ROOT/.venv`).
  6. `bash "$APP_ROOT/packaging/build_app.sh" "$APP_ROOT" "$HOME/Applications"` (mkdir -p).
  7. `~/.local/bin/lecture-sum` symlink → `$APP_ROOT/.venv/bin/lecture-sum`; if `~/.local/bin` not on PATH in an uncommented line of `~/.zshrc`, append the export.
  8. Print: "ติดตั้งเสร็จ ✅ เปิด Lecture Sum จาก Launchpad หรือ ~/Applications" and Claude Code requirement.
- README (Thai, public-friendly): what it is, screenshot (`docs/design/screenshot.png` captured in Task 13), requirements (Apple Silicon Mac, Claude Code logged in, ~2 GB for model), one-line install, update (= rerun), uninstall, CLI usage, privacy note (audio stays local; only transcript text goes to Claude via your Claude Code), roadmap (phases 2–4).

- [ ] **Step 1: test** `tests/test_icon.py`

```python
import subprocess, sys, struct
def test_icon_png(tmp_path):
    out = tmp_path / "i.png"
    subprocess.run([sys.executable, "packaging/make_icon.py", str(out), "64"], check=True)
    data = out.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    w, h = struct.unpack(">II", data[16:24]); assert (w, h) == (64, 64)
```
- [ ] **Step 2–4:** fail → implement → pass. `bash -n install.sh packaging/build_app.sh`.
- [ ] **Step 5: Verify manually:** `LECTURE_SUM_PREFIX=/tmp/ls-test LECTURE_SUM_REPO=file://$PWD bash install.sh` (after committing) → `.app` appears in `~/Applications`, double-click opens the app, `--uninstall` cleans up.
- [ ] **Step 6:** Commit `feat: app bundle, icon, one-line installer, README`.

---

### Task 13: End-to-end verification + PR (reviewer)

- [ ] Full `uv run pytest -q`.
- [ ] Install from the feature branch via `LECTURE_SUM_REPO=file://…` into the real location, open app from `~/Applications`, onboarding with owner's vault (PARA preset) and audio dir; import a real 52-minute lecture recording (course from suggest) → done; open job: click timestamps, transcript sync, speed; record 30 s with a pin; simulate SSD missing (set audio dir to `/Volumes/<missing>` and check notices); toggle themes; screenshots light/dark → `docs/design/screenshot.png`.
- [ ] `git fetch`, push `feat/app-phase1`, open PR to `main` with summary, test output, manual test steps, screenshot.
- [ ] Give the owner step-by-step click paths to try.
