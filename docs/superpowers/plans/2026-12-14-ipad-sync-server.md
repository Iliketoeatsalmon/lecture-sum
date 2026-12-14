# iPad Sync Server — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A TLS-only, token-authenticated sync server (off by default) that exposes `/sync/v1/*` for the future iPad app: QR pairing with cert pinning, change feed with tombstones + long-poll, detail/file downloads, idempotent client-id creates, resumable uploads, ink pages (LWW), Bonjour discovery, and a Settings section to enable/pair/revoke.

**Architecture:** New package `lecturesum/sync/` (certs, auth, feed, api_read, api_write, uploads, server, bonjour). SQLite triggers write a `changes` log. A second uvicorn (TLS) runs in-process when enabled, sharing DB/Catalog/Worker/events with the main app. Main (127.0.0.1) API gets `/api/sync/*` control endpoints for the Settings UI.

**Tech Stack:** existing + `cryptography`, `zeroconf`, `segno`.

**Spec:** `docs/superpowers/specs/2026-12-14-ipad-sync-server-design.md` — binding.

## Global Constraints
- Phase-1/sub-project-1 constraints still apply (main UI server stays 127.0.0.1 with Host/Origin middleware; files < 400 lines; Thai UI; tests no network/real claude/whisper; `LECTURE_SUM_HOME` in tests; Co-Authored-By `Claude Opus 5.5 <noreply@anthropic.com>`).
- Sync server: port 47820 (setting `sync_port`), bind `0.0.0.0`, TLS always (no plaintext listener), disabled unless `settings.sync_enabled` is true.
- Cert: EC P-256 self-signed, 10-year validity, stored in `paths.home()/"sync"/` (`cert.pem`, `key.pem` mode 0600); fingerprint = SHA-256 of the DER cert, lowercase hex.
- Pairing code: 128-bit random, base32 (no padding), single use, 10-minute expiry, max 5 failed attempts per 10 minutes then pairing disabled until a new code is generated.
- Device token: 256-bit random (urlsafe base64); only SHA-256 hash stored; compare with `hmac.compare_digest`.
- Every `/sync/v1/*` route except `GET /sync/v1/hello` and `POST /sync/v1/pair` requires `Authorization: Bearer <token>`; 401 otherwise; update `devices.last_seen`.
- Client-supplied ids: 12 lowercase hex chars (`^[0-9a-f]{12}$`), else 422.
- Size limits: audio 2 GB, PDF 200 MB, ink 5 MB per page; resumable chunk ≤ 8 MB.
- The sync server never accepts filesystem paths from clients.

---

### Task 1: Schema — change log, triggers, ink, devices, jobs.updated_at

**Files:** Create `lecturesum/sync/__init__.py`, `lecturesum/sync/schema.py`, `tests/test_sync_schema.py`; Modify `lecturesum/db.py` (add `jobs.updated_at` column in place, set on create/update), `lecturesum/catalog.py` only if needed for ids.

**Interfaces (produces):**
```python
# lecturesum/sync/schema.py
def install(db: DB) -> None   # idempotent: CREATE TABLE IF NOT EXISTS changes/ink/devices/pair_codes; CREATE TRIGGER IF NOT EXISTS ...
# tables
# changes(seq INTEGER PRIMARY KEY AUTOINCREMENT, entity TEXT NOT NULL, entity_id TEXT NOT NULL, op TEXT NOT NULL, at TEXT NOT NULL)
# ink(doc_id TEXT, page INTEGER, data BLOB NOT NULL, updated_at TEXT NOT NULL, device_id TEXT, PRIMARY KEY(doc_id, page))
# devices(id TEXT PRIMARY KEY, name TEXT, token_hash TEXT UNIQUE, created_at TEXT, last_seen TEXT, revoked INTEGER DEFAULT 0)
# pair_codes(code_hash TEXT PRIMARY KEY, expires_at REAL, used INTEGER DEFAULT 0)
# triggers: AFTER INSERT/UPDATE/DELETE on courses, documents, jobs, ink → INSERT INTO changes(entity, entity_id, op, at)
#   entity names: "course","document","job","ink" (ink entity_id = doc_id || ':' || page); op: "upsert" for insert/update, "delete" for delete
#   pins: AFTER INSERT/DELETE on pins → changes(entity="job", entity_id=job_id, op="upsert") (pins travel with the job)
def latest_seq(db) -> int
```
- `jobs.updated_at`: ALTER TABLE if missing (backfill = created_at); `DB.create_job` sets it; `DB.update` always bumps it.
- `install` is called from `create_app` (main) so changes are logged even when sync is off.

- [ ] Step 1 tests: install twice (idempotent); inserting/updating/deleting a course/document/job writes changes rows with the right entity/op; pin insert logs a job upsert; ink upsert/delete logs `ink` with `doc:page`; jobs.updated_at set on create and bumped on update; existing DB without updated_at migrates. Step 2–4 RED→GREEN→suite. Step 5 commit `feat: sync change log, ink/devices tables`.

---

### Task 2: TLS certificates + pairing + device auth

**Files:** Create `lecturesum/sync/certs.py`, `lecturesum/sync/auth.py`, `tests/test_sync_auth.py`; Modify `pyproject.toml` (+`cryptography>=42`).

**Interfaces:**
```python
# certs.py
def ensure_cert(home: Path | None = None) -> tuple[Path, Path, str]   # (cert_path, key_path, fingerprint_hex); creates once
# auth.py
class Auth:
    def __init__(self, db: DB, clock=time.time)
    def new_pair_code(self) -> tuple[str, float]          # (code, expires_at); invalidates older unused codes; resets failure counter
    def pair(self, code: str, device_name: str, device_id: str | None) -> tuple[str, str]  # (device_id, token); raises PairError("expired"|"invalid"|"locked")
    def verify(self, token: str) -> str | None             # device_id or None; updates last_seen; revoked → None
    def devices(self) -> list[dict]                        # id, name, created_at, last_seen, revoked
    def revoke(self, device_id: str) -> None
```
- Failure lockout: 5 failed `pair` attempts within 10 minutes → `locked` until `new_pair_code()`.
- [ ] Tests: cert created once with stable fingerprint, key file mode 0600; pair success returns token that verifies; code single-use; expired code; 5 failures → locked, new code unlocks; revoke → verify None; token hashes stored (raw token not in DB). Commit `feat: sync TLS cert, pairing and device tokens`.

---

### Task 3: Sync read API (hello, pair, changes + long-poll, details, files)

**Files:** Create `lecturesum/sync/app.py` (FastAPI factory `create_sync_app(db, catalog, worker, auth, fingerprint)`), `lecturesum/sync/feed.py`, `lecturesum/sync/api_read.py`, `tests/test_sync_read.py`.

**Interfaces:**
- `GET /sync/v1/hello` → `{"name":"Lecture Sum","version":…, "fp":fingerprint}` (no auth).
- `POST /sync/v1/pair` `{code, device_name, device_id?}` → `{device_id, token}`; 401 invalid/expired, 423 locked (no auth).
- Auth dependency → 401 `{"detail":"unauthorized"}`.
- `feed.changes(db, catalog, since:int, limit:int=500) -> {"cursor":int, "more":bool, "items":[{"entity","id","op","data"}]}` — collapses multiple changes of the same entity into its latest op/state; `data` = current state for upserts (job: job dict without segments + `segment_count` + `pins`; document: doc dict without pack_md; course: course dict; ink: `{"doc_id","page","updated_at","size"}`), `None` for deletes (or when the row no longer exists → emit delete).
- `GET /sync/v1/changes?since=&limit=&wait=` — if no items and `wait>0` (≤25), await `events` change (poll `events.version()` every 0.25 s off the event loop) up to wait seconds, then return.
- `GET /sync/v1/jobs/{id}` (with segments, summary_md, pins), `GET /sync/v1/documents/{id}` (with pack_md), `GET /sync/v1/documents/{id}/file` (Range, application/pdf), `GET /sync/v1/jobs/{id}/audio` (Range; 404 if unreachable), `GET /sync/v1/courses` (all incl. archived).
- [ ] Tests (TestClient, no TLS needed): hello without auth; pair flow; 401 on every protected route without/with bad token; changes after creating course/doc/job returns upserts; delete → tombstone; cursor pagination with `more`; long-poll returns early when an event bumps (thread that creates a course after 0.3 s); Range 206 on file. Commit `feat: sync read API with change feed and long-poll`.

---

### Task 4: Sync write API (client-id creates, resumable uploads, pack, ink)

**Files:** Create `lecturesum/sync/api_write.py`, `lecturesum/sync/uploads.py`, `tests/test_sync_write.py`; Modify `catalog.create_course(..., course_id=None)` if needed; reuse existing import helpers (`api_jobs` import flow, `api_docs` store flow) by extracting shared functions rather than duplicating (move to `lecturesum/importers.py` if extraction is needed; keep existing behaviour/tests green).

**Interfaces:**
- `POST /sync/v1/courses {id, name, color?}` → 201 or 200 if same id exists (idempotent); name clash with a different id → 409.
- `POST /sync/v1/courses/{course_id}/documents` multipart `file` + `id` + `title?` → same import pipeline as the main API, using the given id; duplicate id → 200 existing.
- `PUT /sync/v1/uploads/{upload_id}?offset=N` raw body ≤ 8 MB → appends at offset (409 `{"offset":current}` on mismatch); stored under `paths.home()/"sync"/"uploads"/<upload_id>.part`; `GET /sync/v1/uploads/{upload_id}` → `{"offset":n}`; `POST /sync/v1/uploads/{upload_id}/finish {kind:"job", id, course_id, title, type, lang, recorded_at?, pins:[{t,label}]}` → runs the audio import pipeline (probe, storage allocate on audio_dir with local fallback flag `use_local`, create job with client id, add pins, wake worker) → job JSON; idempotent on job id; deletes the part file. Abandoned uploads older than 48 h are swept at startup.
- `POST /sync/v1/documents/{id}/pack` → same semantics as main API.
- `PUT /sync/v1/documents/{id}/ink/{page}` body = bytes (≤ 5 MB), header `X-Updated-At` (ISO); if existing `updated_at` > incoming → 409 `{"updated_at": existing}`; else upsert with device_id. `GET /sync/v1/documents/{id}/ink` → `[{page, updated_at, size}]`; `GET …/ink/{page}` → bytes (`application/octet-stream`) + `X-Updated-At`; `DELETE …/ink/{page}`.
- [ ] Tests: idempotent creates (same id twice → one row); id format 422; resumable upload with a mismatched offset → 409 then resume → finish creates a queued job with pins; finish twice → same job; ink LWW (older → 409, newer → overwrite) and ink appears in changes; size limits → 413. Commit `feat: sync write API with resumable uploads and ink`.

---

### Task 5: Server lifecycle, Bonjour, Settings UI

**Files:** Create `lecturesum/sync/server.py` (`SyncServer(db, catalog, worker)` with `start()`, `stop()`, `status()`), `lecturesum/sync/bonjour.py`, `lecturesum/api_sync_control.py` (main-API routes), `lecturesum/web/views/devices.js` (or a section inside settings.js if small), `tests/test_sync_control.py`; Modify `lecturesum/desktop.py` + `lecturesum/devserver.py` (start SyncServer when `settings.sync_enabled`; stop in cleanup), `lecturesum/server.py` (include control router), `lecturesum/config.py` (`sync_enabled: False`, `sync_port: 47820`), `pyproject.toml` (+`zeroconf`, `segno`), `lecturesum/web/views/settings.js`.

**Interfaces:**
- `SyncServer.start()`: ensure_cert → uvicorn `Config(create_sync_app(...), host="0.0.0.0", port=sync_port, ssl_certfile, ssl_keyfile, log_level="warning", timeout_graceful_shutdown=2)` in a daemon thread; register Bonjour `_lecturesum._tcp.local.` (name "Lecture Sum on <hostname>", TXT `fp`, `v=1`); `stop()` reverses; `status()` → `{enabled, running, port, fp, hosts:[{kind:"lan"|"tailscale-dns"|"tailscale-ip", host}], error}`. Hosts: LAN IPv4s from interfaces (exclude loopback/link-local/utun), Tailscale via `/Applications/Tailscale.app/Contents/MacOS/Tailscale status --json` (Self.DNSName without trailing dot, Self.TailscaleIPs[0]) with a 3 s timeout, missing → omitted.
- Main API (127.0.0.1, behind existing middleware): `GET /api/sync/status`; `PUT /api/sync/enabled {enabled}` (persists setting, starts/stops); `POST /api/sync/pair-code` → `{code, expires_at, qr_svg, payload}` where payload = `{"v":1,"hosts":[…],"port":…,"fp":…,"code":…}` JSON and qr_svg = `segno.make(json).svg_inline(scale=6, dark="#000", light="#fff")`; `GET /api/sync/devices`; `DELETE /api/sync/devices/{id}` (revoke).
- Settings UI section "อุปกรณ์ (iPad)": toggle (with note "macOS อาจถามให้อนุญาตการเชื่อมต่อเข้ามา — กด Allow"), status lines (LAN / Tailscale hosts, fingerprint short form), "จับคู่ iPad ใหม่" button → shows QR (inline SVG inserted via a sanitised path: only accept the SVG returned by our API) + countdown, devices list with "เพิกถอน".
- [ ] Tests: control endpoints (status shape; enable → SyncServer.start called — inject a fake SyncServer; pair-code returns payload with fp/hosts/code and an `<svg`; devices list/revoke). Real TLS start test: start SyncServer on an ephemeral port (setting override) in a test, call `GET https://127.0.0.1:<port>/sync/v1/hello` with `ssl` context pinned to the generated cert, then stop — skip if binding fails. Commit `feat: sync server lifecycle, Bonjour, settings UI`.

---

### Task 6: Reference client + real verification + PR (controller dispatches client; controller verifies)

**Files:** Create `tools/sync_client.py` (stdlib only: `http.client` + `ssl` with fingerprint pinning via `ssl.SSLContext` + `getpeercert(binary_form=True)` SHA-256 compare): commands `pair <payload-json-or-file>`, `hello`, `changes [--since N] [--wait 25]`, `upload-audio <file> --course <id> [--title …]` (resumable 8 MB chunks, resumes from `GET /uploads/{id}`), `pdf <doc_id> <out>`, `ink-put <doc_id> <page> <file>`, `watch <job_id>` (long-poll until done). Stores `{host, port, fp, token}` in `~/.lecture-sum-sync-client.json` (0600).
- [ ] Controller: enable sync in the installed app, pair via the client over LAN IP and over the Tailscale name, upload a short recording, watch it reach `done` via long-poll, download a PDF, put/get ink, revoke the device → 401. Then PR.
