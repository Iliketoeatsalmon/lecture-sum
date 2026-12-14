# Lecture Sum App — Design Spec

- วันที่: 2026-12-14
- สถานะ: รอผู้ใช้ตรวจ
- ต้นแบบหน้าตา: `docs/design/mockup-v3.html` (เปิดในเบราว์เซอร์ได้เลย)
- ต่อยอดจาก: v0 CLI (`lecture_sum.py`) ซึ่งใช้งานได้จริงแล้ว

## 1. เป้าหมาย

แอป macOS สำหรับ **อัด/นำเข้าเสียง → ถอดเสียงในเครื่อง → สรุปด้วย Claude → เก็บลง Obsidian** โดยเน้นการเรียนจริง
(คลาสละ ~4 ชม., อาจารย์สอนภาษาอังกฤษ, อัดด้วย iPad) และใช้กับประชุม / voice memo ได้ด้วย
ติดตั้งด้วยคำสั่งเดียวจาก GitHub repo สาธารณะ

**ไม่ใช่เป้าหมาย (ตอนนี้):** แยกเสียงคนพูด, เข้าจาก iPad โดยตรง, ซิงก์คลาวด์, หลายผู้ใช้

## 2. ข้อเท็จจริงจากการทดลอง (ห้ามเปลี่ยนโดยไม่ทดสอบใหม่)

- `mlx-whisper` + `mlx-community/whisper-large-v3-turbo` บน M5: เสียง 52 นาที ถอดใน ~92 วินาที → **ไม่ต้องถอดสดระหว่างอัด**
- **ภาษาต้องเป็น auto-detect เป็นค่าเริ่มต้น** — บังคับ `th` กับคลาสภาษาอังกฤษได้ผลขยะทั้งไฟล์
- เสียงจาก iPad วางในห้องเรียน ถอดได้โดยไม่ต้องลด noise
- Whisper ปล่อยบรรทัดขยะ (".", คำซ้ำยาว) → ใช้ `clean_segments()` ที่มีอยู่แล้ว
- สรุปด้วย `claude -p --model sonnet --tools "" --no-session-persistence` + transcript ทาง stdin ใช้บัญชี Claude Code ของผู้ใช้ ไม่ต้องมี API key (ห้ามใช้ `--bare` เพราะข้ามการอ่าน keychain → auth พัง)
- คุณภาพสรุปจาก prompt ปัจจุบัน (`prompts/lecture.md`) ดีแล้ว — แก้ศัพท์ที่ถอดผิดจากบริบทได้

## 3. ภาพรวมเฟส

| เฟส | ของที่ได้ |
|---|---|
| **1 (spec นี้ลงรายละเอียด)** | แอปมีไอคอน + หน้าแรก + หน้าคลาส (ตัวเล่นเสียง, กดเวลาแล้วเล่น, transcript ไฮไลต์ตาม) + อัดเสียง + เลือกที่เก็บเสียง (SSD) + ตั้งค่า + ธีม + ติดตั้งคำสั่งเดียว |
| 2 | ถาม AI เกี่ยวกับคลาส/ทั้งวิชา (คำตอบมีเวลาให้กดฟัง), กำหนดส่งรวมทุกวิชา, ค้นหาทุกคลาส ⌘K |
| 3 | Flashcard/quiz + ทวนแบบวนการ์ดที่ยังไม่รู้, สรุปก่อนสอบรวมหลายคลาส |
| 4 | Windows (`faster-whisper` + `install.ps1`) |
| 5 | แท็บเล็ต iPad / Android (เชื่อมกับ Mac — วิธีเชื่อมตัดสินใจตอนเริ่มเฟส) |
| 6 | PDF สไลด์ + เขียนด้วยปากกา (Apple Pencil / S Pen) ผูกกับเวลาในเสียง + export PDF ที่มีลายมือ |

แต่ละเฟสมี spec ย่อย/แผนของตัวเอง เฟส 2–4 ในเอกสารนี้เป็นแค่ทิศทาง

## 4. สถาปัตยกรรม (เฟส 1)

```
Lecture Sum.app (ไอคอน)  ──เปิด──▶  lecture-sum app
                                        │
              ┌─────────────────────────┼──────────────────────────┐
              ▼                         ▼                          ▼
     pywebview window          FastAPI (127.0.0.1:<port>)     Worker thread (คิวทีละงาน)
     โหลด http://127.0.0.1     /api/*  + static UI            transcribe → summarize → export
                                        │                          │
                                        ▼                          ▼
                              SQLite (jobs, settings)     lecturesum.core (โค้ดจาก v0)
```

- **ทุกอย่างรันในเครื่อง** bind `127.0.0.1` เท่านั้น พอร์ตสุ่มว่างตอนเปิด
- **โปรเซสเดียว:** หน้าต่าง pywebview อยู่ main thread, uvicorn อยู่ thread แยก, worker อีก thread
- ปิดหน้าต่าง = ปิดแอป (ถ้ามีงานค้าง ถามยืนยันก่อน งานที่ค้างจะกลับเข้าคิวตอนเปิดครั้งหน้า)
- เปิดแอปซ้ำขณะเปิดอยู่: โฟกัสหน้าต่างเดิม (lock file + พอร์ตใน App Support)

### 4.1 โครงสร้างโค้ด

```
lecturesum/
  __init__.py
  __main__.py          # CLI: `lecture-sum <audio> ...` (พฤติกรรมเดิมของ v0) และ `lecture-sum app`
  core.py              # ย้ายจาก lecture_sum.py: clean_segments, fmt_ts, probe_audio, prompts, run_claude, notes
  transcribe/
    __init__.py        # get_backend(): mac arm64 → mlx; อื่นๆ → NotImplemented (เฟส 4)
    mlx_backend.py
  storage.py           # ที่เก็บเสียง, ตรวจ SSD เสียบ/ไม่เสียบ, พื้นที่ว่าง
  db.py                # SQLite: jobs, pins, settings
  worker.py            # คิว + สถานะ + progress
  server.py            # FastAPI routes
  desktop.py           # pywebview + single-instance
  web/                 # index.html, app.css, app.js (ไม่มี build step), icons
prompts/               # lecture.md, meeting.md, memo.md (ของเดิม)
packaging/             # สคริปต์สร้าง Lecture Sum.app + icon
install.sh             # คำสั่งติดตั้งบรรทัดเดียว
tests/
lecture_sum.py         # shim เรียก lecturesum.__main__ เพื่อไม่ให้คำสั่งเดิมพัง
```

ไฟล์ละหน้าที่เดียว ไม่มีไฟล์ไหนควรเกิน ~400 บรรทัด

## 5. ข้อมูล

- ที่เก็บแอป: `~/Library/Application Support/LectureSum/` → `lecturesum.db`, `settings.json`, `app.lock`, `logs/` (override ทั้งโฟลเดอร์ด้วย env `LECTURE_SUM_HOME` สำหรับเทสต์)
- **ที่เก็บเสียง:** ผู้ใช้เลือกได้ในตั้งค่า (ค่าเริ่มต้น `~/Music/LectureSum`) เช่น `/Volumes/Samsung T7/LectureSum`
- transcript cache เก็บใน DB (ไม่พึ่งไฟล์เสียง) → อ่านสรุป/transcript ได้แม้ SSD ไม่ได้เสียบ

ตาราง `jobs`: `id, title, type(lecture|meeting|memo), course, lang, status, progress, error, audio_path, duration, created_at, language, segments_json, summary_md, note_path, transcript_note_path`
- `status`: `recording | queued | transcribing | summarizing | done | error | interrupted`

ตาราง `pins`: `job_id, t_seconds, label` (กด ⌘B ระหว่างอัด)

`settings.json` (ไม่ใช่ตารางใน DB — CLI อ่านได้ตรงๆ): `vault_path, audio_dir, default_lang, theme(auto|light|dark), courses[{name, color}], folders{lecture, meeting, memo}` (โฟลเดอร์ปลายทางใน vault; ค่าเริ่มต้นทั่วไป `Lectures` / `Meetings` / `Voice Memos` — ผู้ใช้ที่ใช้โครง PARA ตั้งเป็น `04 - Resources` / `01 - Projects/Meetings` / `02 - Ideas`), `whisper_rate` (วินาทีประมวลผลต่อวินาทีเสียง ล่าสุด ใช้ประมาณ progress), `onboarded`

## 6. การทำงานหลัก

### 6.1 นำเข้าไฟล์
ลากไฟล์มาวาง/เลือกไฟล์ → **คัดลอก**ไปที่ `audio_dir/<yyyy-mm>/<id>.<ext>` → สร้าง job `queued` พร้อมฟอร์ม (ประเภท, วิชา, ชื่อ, ภาษา) ค่าเริ่มต้น: ชื่อ = ชื่อไฟล์, ภาษา = auto

### 6.2 อัดเสียงในแอป
- `getUserMedia` + `MediaRecorder` ใน webview, ส่งชิ้นทุก 10 วินาที `POST /api/recordings/{id}/chunk?seq=n` → server ต่อท้ายไฟล์ใน `audio_dir`
- ระหว่างอัด: server รัน `caffeinate -i` และหน้าเว็บขอ Wake Lock; แสดงเวลา + ระดับเสียง; ⌘R เริ่ม/หยุด, ⌘B ปักหมุด
- หยุดอัด → job เปลี่ยนเป็น `queued`
- เปิดแอปแล้วเจอ job `recording` ค้าง → ตั้งเป็น `interrupted` แสดงปุ่ม "ประมวลผลส่วนที่อัดได้"
- **ความเสี่ยงที่ต้องลองก่อน (งานแรกของแผน):** ไมค์ใน WKWebView ของ pywebview ต้องมี `NSMicrophoneUsageDescription` ใน Info.plist ของ .app และ webview ต้องอนุญาต media capture
  **ทางสำรอง:** ปุ่มอัดเปิดหน้า `/record` ในเบราว์เซอร์เริ่มต้นแทน (API เดิม)

### 6.3 คิวประมวลผล
ทีละงาน: transcribe (progress ประมาณจาก duration × อัตราที่วัดได้ล่าสุด) → summarize → เขียนโน้ต Obsidian (ใช้ logic เดิมของ v0: โฟลเดอร์ตามประเภท/วิชา, ไม่เขียนทับ, ลิงก์สรุปวิชา)
- สรุปล้มเหลว → `error` + ปุ่ม "ลองใหม่" (ใช้ segments ใน DB ไม่ถอดใหม่)
- ไม่ได้ตั้ง vault → ยังทำงานได้ เก็บสรุปใน DB อย่างเดียว ปุ่ม "เปิดใน Obsidian" ซ่อน

### 6.4 SSD / ที่เก็บเสียง
- `storage.status()` → `{path, available: bool, free_bytes, used_bytes, volume_name}` อัปเดตทุก 10 วินาที แสดงในกล่องแถบข้าง
- `audio_dir` ไม่พร้อม: ห้ามนำเข้า/อัด (แสดงข้อความ + ปุ่ม "ใช้ดิสก์ในเครื่องครั้งนี้"), job ที่ไฟล์อยู่บนดิสก์นั้นแสดง `💾 SSD ไม่ได้เสียบ` และปิดตัวเล่นเสียง แต่อ่านสรุป/transcript ได้
- เปลี่ยน `audio_dir` ในตั้งค่า: ถามว่าจะย้ายไฟล์เดิมไปด้วยไหม (ย้ายใน worker พร้อม progress)

### 6.5 หน้าคลาส
- แท็บ: **สรุป | Transcript** (เฟส 1) — แท็บ ถาม AI / Flashcard แสดงเป็น "เร็วๆ นี้"
- สรุปเรนเดอร์ Markdown ฝั่ง client (`marked` จาก CDN ที่ pin เวอร์ชัน หรือ vendor ไว้ใน `web/vendor/`) และแปลง `[H:MM:SS]` ทุกจุดเป็นปุ่มเล่นเสียง
- ตัวเล่นเสียง: `<audio>` + รูปคลื่นจาก `GET /api/jobs/{id}/peaks` (server คำนวณด้วย ffmpeg ครั้งเดียว แคชใน DB), ความเร็ว 1× / 1.25× / 1.5× / 2×, หมุดเป็นขีดสีส้ม, เลื่อนด้วยการคลิกคลื่น
- transcript ไฮไลต์บรรทัดที่กำลังเล่นและเลื่อนตามอัตโนมัติ (หยุดเลื่อนตามเมื่อผู้ใช้เลื่อนเอง จนกด "กลับไปตำแหน่งที่เล่น")
- ปุ่ม: เปิดใน Obsidian (`obsidian://open?path=`), สรุปใหม่, ลบ (ถามยืนยัน; ลบไฟล์เสียงด้วยเป็นตัวเลือก ไม่ลบโน้ต Obsidian)

### 6.6 หน้าแรก (ตาม mockup)
- การ์ด: ลากไฟล์ | อัดเสียง | **การ์ดที่ 3 = "กำลังทำ"** (คิว + ความคืบหน้า) ในเฟส 1 → เฟส 2 เปลี่ยนเป็น "กำหนดส่ง"
- ล่าสุด 8 รายการ + "ดูทั้งหมด" (หน้าประวัติ: กรองตามวิชา/ประเภท)
- กล่อง "ถาม AI": เฟส 1 ไม่แสดง
- แถบข้าง: หน้าแรก, ประวัติทั้งหมด, วิชา (จาก settings.courses), กล่องสถานะดิสก์, ตั้งค่า, สวิตช์ธีม

### 6.7 ตั้งค่า + ครั้งแรก
เปิดครั้งแรก → หน้าต้อนรับ 3 ขั้น: เลือก Obsidian vault (ข้ามได้) → เลือกที่เก็บเสียง → ตรวจ `claude` (ติดตั้ง + ล็อกอินหรือยัง ด้วยการเรียกสั้นๆ 1 ครั้ง) และดาวน์โหลดโมเดล Whisper (~1.6GB, มี progress)
หน้าตั้งค่า: vault, ที่เก็บเสียง, ภาษาเริ่มต้น, ธีม, จัดการวิชา (ชื่อ, สี — แนะนำจากโฟลเดอร์ที่มีอยู่ใน `<vault>/<folders.lecture>`) และโฟลเดอร์ปลายทางของแต่ละประเภท

### 6.8 ธีม
`auto | light | dark` เก็บใน settings, สลับได้จากแถบข้าง, ผิวกระจกตาม mockup (CSS tokens แยก light/dark)
หน้าต่าง pywebview ใช้ vibrancy ของ macOS ถ้าเปิดได้ ไม่งั้นใช้พื้นหลัง gradient ใน CSS

## 7. API (เฟส 1)

| Method | Path | หน้าที่ |
|---|---|---|
| GET | `/api/status` | เวอร์ชัน, claude พร้อมไหม, โมเดลพร้อมไหม, storage status |
| GET/PUT | `/api/settings` | อ่าน/บันทึกตั้งค่า |
| GET | `/api/courses/suggest` | โฟลเดอร์ย่อยใน `<vault>/<folders.lecture>` |
| GET | `/api/jobs?type=&course=&limit=` | รายการ |
| POST | `/api/jobs` (multipart: file + meta) | นำเข้าไฟล์ |
| GET/PATCH/DELETE | `/api/jobs/{id}` | รายละเอียด/แก้ชื่อ-วิชา/ลบ |
| POST | `/api/jobs/{id}/retry` | สรุปใหม่ |
| GET | `/api/jobs/{id}/audio` | stream เสียง (รองรับ Range) |
| GET | `/api/jobs/{id}/peaks` | รูปคลื่น |
| POST | `/api/recordings` | เริ่มอัด → job id |
| POST | `/api/recordings/{id}/chunk?seq=` | ต่อชิ้นเสียง (seq ซ้ำ = ข้าม, idempotent) |
| POST | `/api/recordings/{id}/pin` | ปักหมุด |
| POST | `/api/recordings/{id}/stop` | หยุด → queued |
| GET | `/api/events` | SSE: สถานะงาน/ดิสก์ เปลี่ยน |

## 8. การติดตั้ง

```
curl -fsSL https://raw.githubusercontent.com/Iliketoeatsalmon/lecture-sum/main/install.sh | bash
```
`install.sh`:
1. ตรวจ macOS + Apple Silicon (ไม่ใช่ → บอกว่ายังไม่รองรับ แล้วจบ)
2. ffmpeg: ถ้าไม่มีและมี Homebrew → `brew install ffmpeg`; ไม่มี Homebrew → บอกวิธีแล้วจบ
3. `uv` (ถ้าไม่มี ติดตั้งจากสคริปต์ทางการ) → ใช้จัดการ Python + dependencies
4. clone/อัปเดต repo ไปที่ `~/Library/Application Support/LectureSum/app`
5. `uv sync` ติดตั้ง dependencies ตาม `pyproject.toml` (ย้ายจาก requirements*.txt)
6. สร้าง `~/Applications/Lecture Sum.app` (Info.plist มี `NSMicrophoneUsageDescription`, ไอคอน .icns) + คำสั่ง `lecture-sum` ใน `~/.local/bin` (ชื่อเดิมของ v0)
7. รันซ้ำ = อัปเดต; มี `--uninstall`
8. ไม่แตะ shell rc ถ้าไม่จำเป็น; ถ้าต้องเพิ่ม PATH ให้เช็คบรรทัดที่ไม่ใช่ comment

**ข้อกำหนด repo สาธารณะ:** ห้ามมี path/ชื่อ/รหัสวิชาส่วนตัวในโค้ดหรือค่าเริ่มต้น (ใช้ได้เฉพาะในเทสต์เป็นข้อมูลสมมติ) README บอกเงื่อนไข: Mac Apple Silicon, Claude Code ที่ล็อกอินแล้ว

## 9. การจัดการข้อผิดพลาด

| กรณี | พฤติกรรม |
|---|---|
| `claude` ไม่มี/ไม่ได้ล็อกอิน | แบนเนอร์บนหน้าแรก + วิธีแก้; งานถอดเสียงยังทำได้ สรุปขึ้น error ให้ลองใหม่ทีหลัง |
| โหลดโมเดลไม่สำเร็จ | job `error` พร้อมข้อความ + ลองใหม่ |
| ไฟล์เสียงเสีย/ffprobe อ่านไม่ได้ | ปฏิเสธตอนนำเข้า แจ้งชัดเจน |
| ดิสก์เต็มระหว่างอัด | หยุดอัด, เก็บส่วนที่ได้, แจ้งเตือน |
| แอปปิดกลางงาน | เปิดใหม่: `transcribing/summarizing` → กลับเข้าคิว, `recording` → `interrupted` |

## 10. การทดสอบ

- **pytest** (ไม่มี network/โมเดลจริง): core เดิม 14 เทสต์ต้องผ่านต่อ, db, worker (mock transcribe/claude), storage (ไดเรกทอรีหายไป = SSD ไม่เสียบ), API ด้วย FastAPI TestClient (นำเข้า, chunk ซ้ำ/ข้ามลำดับ, retry, Range ของ audio)
- **ทดสอบจริงโดยผู้ตรวจ (ผม):** รัน install.sh บนเครื่องนี้ (ติดตั้งไปที่ path ทดสอบ), เปิดแอป, นำเข้า `a real lecture recording` จนได้สรุป, อัด 30 วินาที, กดเวลาแล้วเล่น, ถอด/จำลอง SSD หาย, สลับธีม + จับภาพหน้าจอเทียบ mockup
- **ผู้ใช้ลองเอง:** ส่งเส้นทางกดทีละขั้น

## 11. Git / Repo

- สร้าง GitHub repo สาธารณะ `lecture-sum` (บัญชี GitHub ที่ล็อกอินใน `gh`), push `main` = v0 ที่มีอยู่
- งานเฟส 1 ทำบน branch `feat/app-phase1` แล้วเปิด PR
- เขียนโค้ดโดย Sonnet subagents ตามแผน; ผู้ตรวจรันเทสต์/ทดสอบจริงเองก่อนรายงาน
