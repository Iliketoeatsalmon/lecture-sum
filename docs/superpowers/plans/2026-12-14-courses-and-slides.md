# Course Folders + Slide PDFs + AI Study Pack — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Courses become first-class folders (course page with lectures + slide PDFs), PDFs can be imported per course and turned into an AI "study pack" (topic summary with page refs, prerequisites, exercises with hidden solutions, extra knowledge) shown beside an in-app PDF viewer and exported to Obsidian.

**Architecture:** Two new SQLite tables (`courses`, `documents`) in a new `lecturesum/catalog.py` (keep `db.py` focused on jobs) sharing the same connection/lock; new routers `api_courses.py` and `api_docs.py`; study-pack generation in `lecturesum/studypack.py` (claude CLI with Read tool) driven by the existing Worker queue (audio jobs first); Obsidian export in `lecturesum/studypack_export.py`; frontend views `views/course.js`, `views/doc.js`.

**Tech Stack:** existing (FastAPI, SQLite, vanilla ES modules) + `pypdf`.

**Spec:** `docs/superpowers/specs/2026-12-14-courses-and-slides-design.md` — read it first; it is binding.

## Global Constraints
- Phase-1 Global Constraints still apply (127.0.0.1, Host/Origin middleware, files < 400 lines, Thai UI, no personal data, tests use no network / real claude / real whisper, `LECTURE_SUM_HOME` in tests, Co-Authored-By trailer `Claude Opus 5.5 <noreply@anthropic.com>`).
- Study-pack command (verified): `claude -p --model <claude_model> --allowedTools Read --add-dir <course docs dir> --no-session-persistence "<prompt>"`, stdin `/dev/null`, timeout 1200 s. Never `--bare`, never `--dangerously-skip-permissions`.
- PDFs stored at `paths.home()/"documents"/<course_id>/<doc_id>.pdf` (local disk, never on the audio SSD).
- Page refs format in pack Markdown: `[p.N]` or `[p.N–M]` (en dash or hyphen accepted when parsing).
- Exercises' solutions inside `<details><summary>เฉลย</summary>…</details>`.
- Every new row has stable 12-hex id + `created_at`/`updated_at` (ISO local) for future iPad sync.
- Existing APIs/CLI keep working; `jobs.course` stays the course NAME; add `jobs.course_id`.

---

### Task 1: Catalog storage (courses + documents tables, migration)

**Files:** Create `lecturesum/catalog.py`, `tests/test_catalog.py`; Modify `lecturesum/db.py` (expose connection/lock for reuse; `ALTER TABLE jobs ADD COLUMN course_id TEXT` when missing; `create_job(..., course_id=None)`; `list(..., course_id=None)`).

**Interfaces (produces):**
```python
@dataclass
class Course: id: str; name: str; color: str; created_at: str; updated_at: str; archived: bool
@dataclass
class Document: id: str; course_id: str; title: str; filename: str; path: str; pages: int; size: int; sha256: str
    created_at: str; updated_at: str; pack_status: str; pack_md: str | None; pack_error: str | None
    pack_model: str | None; pack_updated_at: str | None; note_path: str | None
PACK_STATUSES = ("none", "queued", "working", "done", "error")
PRESET_COLORS = ["#3b82f6", "#8b5cf6", "#30d158", "#ff9f0a", "#ff375f", "#64d2ff", "#bf5af2", "#ffd60a"]

class Catalog:
    def __init__(self, db: DB)                      # same sqlite connection + lock as DB
    # courses
    def migrate(self, settings_courses: list[dict]) -> None   # idempotent; seeds from settings + distinct jobs.course, backfills jobs.course_id
    def courses(self, include_archived=False) -> list[Course]  # ordered by name
    def course(self, course_id) -> Course | None
    def course_by_name(self, name) -> Course | None
    def ensure_course(self, name) -> Course          # get-or-create (used when legacy callers pass a name)
    def create_course(self, name, color=None) -> Course       # ValueError("duplicate") on unique clash; color default = next preset
    def update_course(self, course_id, *, name=None, color=None) -> Course  # rename updates jobs.course + jobs.course_id rows atomically
    def delete_course(self, course_id, *, archive=False) -> None # ValueError("not empty") if lectures/docs exist and not archive
    def counts(self) -> dict[str, dict]              # {course_id: {"lectures": n, "documents": m}}
    # documents
    def create_document(self, *, course_id, title, filename, path, pages, size, sha256) -> Document
    def document(self, doc_id) -> Document | None
    def documents(self, course_id=None) -> list[Document]      # newest first; pack_md NOT loaded (None)
    def find_document_by_sha(self, course_id, sha256) -> Document | None
    def update_document(self, doc_id, **fields) -> Document    # validates pack_status; unknown field → ValueError; bumps updated_at
    def delete_document(self, doc_id) -> None
    def next_pack(self) -> Document | None           # oldest pack_status=queued
    def recover_packs(self) -> None                  # working → queued
```

- [ ] **Step 1: tests** (`tests/test_catalog.py`)
```python
import pytest
from lecturesum.db import DB
from lecturesum.catalog import Catalog

@pytest.fixture
def cat(tmp_path):
    db = DB(tmp_path / "t.db")
    return db, Catalog(db)

def test_migrate_seeds_from_settings_and_jobs(cat):
    db, c = cat
    db.create_job(title="L", type="lecture", course="EE101", lang="auto", audio_path=None)
    c.migrate([{"name": "CS210", "color": "#8b5cf6"}])
    names = [x.name for x in c.courses()]
    assert names == ["CS210", "EE101"]
    ee = c.course_by_name("EE101")
    assert db.list()[0].course_id == ee.id
    c.migrate([{"name": "CS210", "color": "#8b5cf6"}])  # idempotent
    assert len(c.courses()) == 2

def test_create_duplicate_and_rename_propagates(cat):
    db, c = cat
    a = c.create_course("EE101")
    with pytest.raises(ValueError):
        c.create_course("EE101")
    j = db.create_job(title="L", type="lecture", course="EE101", lang="auto", audio_path=None, course_id=a.id)
    c.update_course(a.id, name="EE101 Circuits")
    assert db.get(j.id).course == "EE101 Circuits"

def test_delete_nonempty_requires_archive(cat):
    db, c = cat
    a = c.create_course("EE101")
    c.create_document(course_id=a.id, title="CH1", filename="ch1.pdf", path="/x", pages=3, size=10, sha256="ab")
    with pytest.raises(ValueError):
        c.delete_course(a.id)
    c.delete_course(a.id, archive=True)
    assert c.courses() == [] and c.courses(include_archived=True)[0].archived

def test_documents_pack_queue_and_recover(cat):
    _, c = cat
    a = c.create_course("EE101")
    d1 = c.create_document(course_id=a.id, title="A", filename="a.pdf", path="/a", pages=1, size=1, sha256="1")
    d2 = c.create_document(course_id=a.id, title="B", filename="b.pdf", path="/b", pages=1, size=1, sha256="2")
    c.update_document(d1.id, pack_status="queued"); c.update_document(d2.id, pack_status="queued")
    assert c.next_pack().id == d1.id
    c.update_document(d1.id, pack_status="working"); c.recover_packs()
    assert c.document(d1.id).pack_status == "queued"
    assert c.documents(a.id)[0].pack_md is None
    assert c.find_document_by_sha(a.id, "2").id == d2.id
    with pytest.raises(ValueError):
        c.update_document(d1.id, pack_status="weird")
    assert c.counts()[a.id] == {"lectures": 0, "documents": 2}
```
- [ ] **Step 2:** run → fail. **Step 3:** implement (`CREATE TABLE IF NOT EXISTS courses(... name TEXT UNIQUE ...)`, `documents(...)`, index on documents.course_id; `jobs.course_id` column added via PRAGMA table_info check). **Step 4:** pass + full suite. **Step 5:** commit `feat: courses + documents catalog with migration`.

---

### Task 2: Courses API + course-aware jobs/recordings

**Files:** Create `lecturesum/api_courses.py`, `tests/test_api_courses.py`; Modify `server.py` (create `Catalog`, run `migrate(config.load()["courses"])` at app creation, include router), `api_jobs.py` + `recording.py` + `native_rec.py` (accept `course_id`; if only `course` name given → `catalog.ensure_course(name)`; set both `course` and `course_id`), `worker.py` (unchanged behaviour; uses `job.course` name).

**Interfaces:** routes per spec §5 for courses:
- `GET /api/courses` → `[{id,name,color,archived,created_at,updated_at,lecture_count,document_count}]`
- `POST /api/courses` `{name, color?}` → 201 course (409 `{"detail":"มีวิชานี้แล้ว"}`; 422 empty/too-long name > 80 chars or bad color `^#[0-9a-fA-F]{6}$`)
- `PATCH /api/courses/{id}` `{name?, color?}`; `DELETE /api/courses/{id}?archive=1` (409 `{"detail":"วิชานี้ยังมีคลาสหรือสไลด์"}` when not empty and no archive)
- `GET /api/courses/{id}` → course + `lectures` (job dicts without segments, newest first) + `documents` (doc dicts without pack_md)
- `POST /api/jobs` and `POST /api/recordings` and `POST /api/native/start` accept `course_id` (unknown id → 422).
- Keep `/api/courses/suggest` working (it's the vault-folder suggestion; do not rename).

- [ ] **Step 1: tests** — CRUD + 409/422 cases; GET detail lists only that course's jobs; importing audio with `course_id` sets both fields; legacy `course` name creates the course; renaming course updates listed job's `course`. (Use TestClient with `base_url="http://127.0.0.1"`, monkeypatch `core.probe_audio` as existing tests do.)
- [ ] **Step 2–4:** fail → implement → pass + full suite. **Step 5:** commit `feat: courses API and course-aware imports/recordings`.

---

### Task 3: Documents API (PDF import, file serving)

**Files:** Create `lecturesum/api_docs.py`, `lecturesum/pdfinfo.py`, `tests/test_api_docs.py`; Modify `pyproject.toml` (add `pypdf>=4`), `server.py` (include router).

**Interfaces:**
- `pdfinfo.inspect(path) -> {"pages": int}`; raises `PdfError(msg)` if not a PDF (`%PDF` magic in first 1024 bytes) or pypdf can't read/count pages (encrypted without empty password → PdfError "PDF ถูกล็อกรหัสผ่าน").
- `POST /api/courses/{course_id}/documents` multipart `file` (+ `title?`): stream to temp (1 MiB chunks, abort with 413 beyond 200 MB), sha256 while streaming, inspect (422 with Thai detail), duplicate in same course → 200 `{...doc, "duplicate": true}`, else copy to `paths.home()/documents/<course_id>/<doc_id>.pdf` and create row; title default = filename stem. All blocking work off the event loop; temp always removed; row removed if copy fails.
- `GET /api/documents?course_id=` → list (no pack_md); `GET /api/documents/{id}` → full incl. pack_md; `PATCH` `{title}`; `DELETE` → removes file + row (not Obsidian files); 409 while `pack_status` in queued/working.
- `GET /api/documents/{id}/file` → `FileResponse(media_type="application/pdf", headers={"Content-Disposition": 'inline; filename="doc.pdf"', "Content-Security-Policy": "sandbox", "X-Content-Type-Options": "nosniff"})`.
- Document JSON: dataclass fields + `"course_name"`.

- [ ] **Step 1: tests** — build a tiny valid PDF in tests with pypdf (`PdfWriter().add_blank_page(...)` ×3, write to BytesIO); import ok (pages 3, file exists under LECTURE_SUM_HOME/documents/…); non-PDF → 422; duplicate → `duplicate: true` and still one row; file endpoint returns `application/pdf` + CSP header; delete removes file; delete while queued → 409; unknown course → 404.
- [ ] **Step 2–4:** fail → implement → pass + full suite. **Step 5:** commit `feat: slide PDF import and serving`.

---

### Task 4: Study pack generation + worker queue + Obsidian export

**Files:** Create `lecturesum/studypack.py`, `lecturesum/studypack_export.py`, `lecturesum/prompts/slides.md`, `tests/test_studypack.py`; Modify `worker.py` (handle packs), `api_docs.py` (add `POST /api/documents/{id}/pack`).

**Interfaces:**
- `studypack.build_prompt(*, pdf_path, pages, title, course) -> str` — from `prompts/slides.md` with placeholders `{pdf_path} {pages} {title} {course} {chunks}` where `{chunks}` lists the Read page ranges (`"1-20", "21-40", …`).
- `studypack.run(*, pdf_path, pages, title, course, model, timeout=1200) -> str` — runs the Global-Constraints command with `--add-dir <dir of pdf>`; returns stripped Markdown (use `core.strip_model_wrappers`); raises `core.SummaryError` on non-zero/timeout/empty/missing `claude`. Refuse `pages > 300` → `SummaryError("ไฟล์ยาวเกินไป — แยกเป็นบทก่อน")`.
- `studypack_export.to_obsidian_md(pack_md, *, pdf_name) -> str` — converts `[p.N]`/`[p.N–M]`/`[p.N-M]` → `[[<pdf_name>#page=N|p.N]]` (range uses first page, label keeps range), converts `<details><summary>X</summary>BODY</details>` → `> [!example]- X\n> BODY…` (every BODY line prefixed `> `).
- `studypack_export.export(doc, course_name, pack_md, *, vault, folders, date) -> str` — resolves course folder like `core.resolve_output_dir(vault, "lecture", course_name, folders)` then `/Slides/`; copies PDF as `<sanitized title>.pdf` (if exists with different sha → ` (2)`); writes/overwrites note at `doc.note_path` if it exists inside that folder else `<date> <title> - ชุดทบทวน.md`; frontmatter `title, created, tags: [slides, lecture-sum, <course>], source: <pdf name>`; footer link `[[<course dir name> - สรุปวิชา]]` when that file exists. Returns note path. All vault filesystem calls go through `fs_guard.run(..., key=("vault_write", vault))` with a generous timeout (30 s); timeout → raise `core.SummaryError("รออนุญาตให้เข้าถึงโฟลเดอร์ Obsidian")`.
- Worker: in `_loop`, prefer `db.next_queued()` (audio); only when none, take `catalog.next_pack()`; process: status working → `studypack.run` → `pack_md`, `pack_model`, `pack_updated_at`, status done → if vault set, `export` → `note_path` (export failure leaves pack done but sets `pack_error` with the message); exceptions → status error + `pack_error`; `events.bump()` after each update; `catalog.recover_packs()` at start. Inject `run_pack=None, export_pack=None` constructor params (lazy lookup like summarize) for tests.
- `POST /api/documents/{id}/pack` → 409 if queued/working; else set queued, clear pack_error, `worker.wake()`; returns doc.

- [ ] **Step 1: tests** — prompt contains chunk ranges for 45 pages (`1-20`, `21-40`, `41-45`); run() builds the exact argv (monkeypatch subprocess.run; assert `--allowedTools Read`, `--add-dir <dir>`, no `--bare`); >300 pages refused; to_obsidian_md conversions (page link, range, details→callout multi-line); export writes PDF copy + note into `<vault>/<lecture folder>/<course>/Slides/` and re-export overwrites the same note; worker processes queued audio before queued pack (fake backend + fake run_pack recording call order); pack error path; POST pack 409 while working.
- [ ] **Step 2–4:** fail → implement → pass + full suite. **Step 5:** commit `feat: AI study pack from slides with Obsidian export`.

---

### Task 5: Frontend — courses in sidebar + course page

**Files:** Create `lecturesum/web/views/course.js`, `lecturesum/web/course.css`; Modify `web/app.js` (sidebar courses from `/api/courses` with counts + "＋ วิชาใหม่" sheet; routes `#/course/<id>`; state.courses refreshed on SSE), `web/index.html` (css), `web/views/home.js` + `web/rec-ui.js` (record/import forms accept a preset course: `{course_id, course_name, locked:true}` with a small "เปลี่ยนวิชา" link), `web/views/settings.js` (course management now uses `/api/courses`; keep color presets), `web/api.js` if needed.

**Behaviour:** per spec §4.3 — course header (editable name, color dot, buttons ⏺ อัดในวิชานี้ / ⬆︎ นำเข้าเสียง / 📄 เพิ่มสไลด์ PDF), page-wide drop zone (audio → `POST /api/jobs` with `course_id`; PDF → `POST /api/courses/<id>/documents`), tabs คลาส (jobRow list) and สไลด์ (doc cards with status pill + "✨ สรุปสไลด์" button → POST pack; card click → `#/doc/<id>`), empty states, SSE `update` refreshes lists without wiping open forms. Sidebar active state for the current course. Escape all user text; validate colors.

- [ ] **Step 1:** implement. **Step 2:** `node --check` all touched files; `uv run pytest -q`. **Step 3:** commit `feat: course folders UI`.

---

### Task 6: Frontend — document page (PDF viewer + study pack)

**Files:** Create `lecturesum/web/views/doc.js`, `lecturesum/web/doc.css`; Modify `web/markdown.js` (sanitizer: allow `details`/`summary` elements; add `renderPack(md, onPage)` that converts `[p.N]`/`[p.N–M]` text into `<button class="pg" data-p="N">p.N</button>` in text nodes outside code/pre/buttons), `web/app.js` (route `#/doc/<id>`), `web/views/home.js` (active card lists packs in queued/working).

**Behaviour:** per spec §4.3 — split view: left `<iframe>` of `/api/documents/<id>/file#page=N` (reload src with new fragment to jump; prev/next/page-number input), right pack panel (states: none → big "✨ สรุปสไลด์" button with estimate "ประมาณ N วินาที" = pages×3; queued/working → progress state; done → rendered pack + "สรุปใหม่" + "เปิดใน Obsidian" (`obsidian://open?path=` when note_path); error → message + ลองใหม่). Header: title (inline rename via PATCH), course breadcrumb link, pages count, delete (confirm). Page buttons jump the viewer. Responsive: stack vertically under 900 px.

- [ ] **Step 1:** implement. **Step 2:** `node --check`; pytest. **Step 3:** commit `feat: slide viewer with study pack`.

---

### Task 7: End-to-end verification + PR (controller)
- [ ] Full `uv run pytest -q`.
- [ ] Reinstall via `LECTURE_SUM_REPO=file://… LECTURE_SUM_BRANCH=feat/courses-docs bash install.sh`; open app; check migrated courses in sidebar.
- [ ] In the Industrial Electronics course page: add the CH1 slide PDF (23 pages) → สรุปสไลด์ → verify page buttons jump, solutions fold, Obsidian note + PDF copy (page link opens), screenshots dark/light.
- [ ] Record from the course page → job lands in that course.
- [ ] Push branch, open PR with summary/tests/manual steps; owner decides merge.
