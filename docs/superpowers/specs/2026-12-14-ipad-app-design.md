# แอป iPad (Swift) — Design Spec (Sub-project 3)

- วันที่: 2026-12-14 · สถานะ: ผู้ใช้อนุมัติแบบร่างในแชตแล้ว
- งานใหญ่ทั้งหมด: (1) วิชา + สไลด์ + ชุดทบทวน ✅ → (2) sync server บน Mac ✅ → **(3) แอป iPad (spec นี้)** — รวม export PDF พร้อมลายมือจากข้อ 4 มาไว้ในข้อนี้ด้วยตามที่ผู้ใช้ขอ
- อุปกรณ์: iPad ที่ใช้ iPadOS 27 · Mac มี Xcode 26.4.1 (ใช้ build/test ได้) และผู้ใช้จะลง Xcode 27 เพื่อติดตั้งลงเครื่องจริง · ใช้ Apple ID ฟรี (ไม่มี iCloud/push, ต้องเซ็นแอปใหม่ทุก 7 วัน)
- API ที่ใช้: `docs/superpowers/specs/2026-12-14-ipad-sync-server-design.md` (binding) และ reference client `tools/sync_client.py`

## 1. ขอบเขต v1 (ผู้ใช้เลือกครบทุกข้อ)
1. **สมุดสไลด์ + ปากกา:** เปิด PDF ของวิชา เขียนด้วย Apple Pencil ทับแต่ละหน้า ลายมือ sync กลับ Mac
2. **อัดเสียงในแอป:** อัดคลาสยาว 4 ชม. ได้ อยู่เบื้องหลังหรือล็อกจอก็อัดต่อ ปักหมุดได้ อัดเสร็จอัปโหลดให้ Mac ถอดเสียงและสรุป
3. **อ่านสรุปและชุดทบทวน:** ดูสรุปคลาส ทรานสคริปต์ และชุดทบทวนสไลด์ (เฉลยพับได้ และกด `p.N` แล้วไปหน้านั้นในสมุด)
4. **นำเข้า PDF จาก iPad:** จาก Files, AirDrop หรือ "เปิดด้วย" แล้วส่งให้ Mac (สั่งสรุปสไลด์ได้)
5. **Export PDF ที่เขียนแล้ว:** รวมสไลด์กับลายมือเป็น PDF ใหม่ แล้วส่งต่อผ่าน share sheet

## 2. โครงสร้างโค้ด (`ipad/` ใน repo)
```
ipad/
  LectureSumKit/      Swift package (iOS 26 + macOS 15): ไม่มี UI — ทดสอบด้วย `swift test` บน Mac ได้
    Models            Course, Document, Job (+Pin, Segment), InkPage, PairingPayload
    LocalStore        SQLite (system `SQLite3`, wrapper บาง ๆ) เก็บสำเนาข้อมูล + outbox + cursor/epoch
    Transport         URLSession + pin ลายนิ้วมือ leaf cert เอง (ตรวจก่อนส่ง token ทุกครั้ง), เลือก host
    TokenStore        protocol; Keychain implementation
    SyncEngine        actor: pull (changes/long-poll/epoch/reset) + push (outbox) + id remap
  App/                SwiftUI app (iPad only) — หน้าจอ, recorder, notebook, export, background upload
  project.yml         XcodeGen
  install.sh          build + ติดตั้งลง iPad ผ่าน Wi-Fi (รันซ้ำทุก 7 วัน)
  README.md           ขั้นตอนตั้งค่าครั้งแรก
```
- ไม่มี dependency ภายนอก (Apple frameworks เท่านั้น)
- bundle id และ team id **ไม่อยู่ใน repo**: `install.sh` อ่าน team จาก Xcode ของเครื่อง และสร้าง bundle id เฉพาะเครื่องเก็บไว้ใน `ipad/.local.env` (gitignored)

## 3. ข้อมูลในเครื่อง (LocalStore)
- ตาราง `courses`, `documents`, `jobs` (สำเนาจาก feed ตาม field ของ sync API), `ink(doc_id, page, data, updated_at, dirty)`, `outbox(seq, kind, payload, state, attempts, last_error)`, `kv(key, value)` สำหรับ `epoch`, `cursor`, ข้อมูลการจับคู่ (ยกเว้น token ที่อยู่ใน Keychain)
- ไฟล์: `Documents/PDF/<doc_id>.pdf` (โหลดตอนเปิดครั้งแรกแล้ว cache), `Recordings/<job_id>.m4a`, `Exports/`
- รายการที่ iPad สร้างเองมีสถานะ `pending` จนกว่า server ยืนยัน และแสดงในรายการพร้อมป้าย "รอส่ง"

## 4. Sync
- **จับคู่:** สแกน QR (VisionKit `DataScannerViewController`) หรือวาง payload → ลอง host ตามลำดับ → `hello` ต้องมี fp ตรงกับ QR → `pair` → token ลง Keychain
  - fp เชื่อจาก QR เท่านั้น; TXT ของ Bonjour ใช้แค่จับคู่ว่าเป็น Mac เครื่องเดิม
- **หา Mac:** `NWBrowser` หา `_lecturesum._tcp` ที่ TXT `fp` ตรง → ใช้ host นั้นก่อน, ไม่เจอ → host จาก QR (LAN → MagicDNS → Tailscale IP)
- **ดึง (pull):** ตอนแอป active และทุกครั้งที่กลับมา foreground: `changes?since=cursor&wait=25` วนจน `more=false`
  - `epoch` เปลี่ยนหรือ `reset=true` → cursor 0, ดึงใหม่ทั้งหมด แล้วลบรายการในเครื่องที่ไม่ได้ถูก upsert ใน snapshot (ยกเว้น pending)
  - `delete` → ลบออกจากเครื่อง (ไฟล์ PDF cache ด้วย; ลายมือที่ยังไม่ได้ส่งเก็บไว้ใน `Exports/orphan-ink/`)
  - วิชาที่ archived ซ่อนพร้อมของข้างใน
  - ink id `<doc_id>:<page>` แยกที่ `:` ตัวสุดท้าย, ดึงข้อมูลลายมือเมื่อ `updated_at` ใหม่กว่าในเครื่องและหน้านั้นไม่ dirty
- **ส่ง (push / outbox):** ทำตามลำดับ seq, ลองใหม่แบบ backoff, งานที่ต้องอาศัยวิชาจะรอจนวิชาถูกยืนยันก่อน
  - สร้างวิชา: 409 `{id}` → remap id ในเครื่องเป็นของ server
  - PDF/เสียง: อัปโหลดแบบต่อได้ (`GET uploads/{id}` → `PUT ?offset=` ทั้งก้อนที่เหลือ → `finish`) ; PDF ที่ซ้ำ `duplicate:true` → remap
  - `finish` ตอบ 409 busy → รอแล้วลองใหม่ (retry จะได้ 200 ของเดิม)
  - ลายมือ: รวบเป็นค่าล่าสุดต่อหน้า → `PUT ink` พร้อม `X-Updated-At` = เวลาแก้ล่าสุด (มี timezone); 409 → ของ server ใหม่กว่า: เก็บของเราเป็นสำเนาใน `Exports/conflicts/` แล้วรับของ server
  - **ไม่ใช้ DELETE ลายมือ** ลบหน้า = PUT ภาพวาดเปล่า
- **อัปโหลดเบื้องหลัง:** เสียงและ PDF ใช้ background `URLSession` (`uploadTask(fromFile:)`); ถ้าต้องต่อจาก offset > 0 ให้ทำไฟล์ชิ้นส่วนที่เหลือก่อน; delegate ของ session ตรวจ fp เหมือนเดิม

## 5. หน้าจอ (ภาษาไทย, ใช้ได้ทั้ง dark/light)
- **Sidebar (NavigationSplitView):** วิชา + "＋ วิชาใหม่", ปุ่มตั้งค่า, สถานะการเชื่อมต่อ (เชื่อมแล้ว / ไม่เจอ Mac / ยังไม่จับคู่) และจำนวนงานรอส่ง
- **หน้าวิชา:** แท็บ "คลาส" และ "สไลด์" + ปุ่ม ⏺ อัดเสียง, 📄 นำเข้า PDF
  - คลาส: ชื่อ วันที่ สถานะ (รอส่ง / กำลังถอดเสียง xx% / เสร็จ) → เปิดอ่านสรุป + ทรานสคริปต์ (+ เล่นเสียงในเครื่องถ้ามี)
  - สไลด์: ปกเอกสาร จำนวนหน้า สถานะชุดทบทวน → เปิดสมุด, ปุ่ม ✨ สรุปสไลด์, 📖 ชุดทบทวน, ⤴︎ export
- **อ่านสรุป/ชุดทบทวน:** WKWebView render markdown ด้วยสำเนา `lecturesum/web/markdown.js` (sanitizer เดิม; copy เข้า bundle ตอน build), ลิงก์ `p.N` → เปิดสมุดที่หน้านั้น
- **สมุด:** `PDFView` + `PDFPageOverlayViewProvider` ใส่ `PKCanvasView` ต่อหน้า, `PKToolPicker`, นิ้ว = เลื่อนหน้า / Pencil = เขียน, บันทึกอัตโนมัติ (debounce 1 วินาที) และตอนออกจากหน้า
- **อัดเสียง:** หน้าต่างอัด (เวลา, ระดับเสียง, ปุ่มหยุดชั่วคราว/หยุด, "📌 ปักหมุด" + ชื่อหมุด), เลือกวิชาและชื่อคลาส, แถบ "กำลังอัด" แสดงค้างทุกหน้าจอ
- **ตั้งค่า:** จับคู่/เลิกจับคู่, Mac ที่จับคู่ + host ที่ใช้อยู่, ลองเชื่อมต่อ, คิวรอส่ง (ลองใหม่/ดู error), วันหมดอายุของแอป (7 วัน) พร้อมวิธีติดตั้งใหม่

## 6. อัดเสียง
- `AVAudioEngine` input → `AVAssetWriter` (AAC mono 48 kHz ~64 kbps ≈ 115 MB / 4 ชม.) แบบ fragmented MP4 (`movieFragmentInterval` 1 วินาที) → แอปถูกปิด/แบตหมด ไฟล์ยังเปิดได้ถึงวินาทีล่าสุด
- `UIBackgroundModes: audio`, session `.playAndRecord`/`.record` + `.allowBluetooth`; สายเข้า/Siri → หยุดชั่วคราวอัตโนมัติแล้วกลับมาอัดต่อในไฟล์เดิม
- เปิดแอปใหม่แล้วเจอไฟล์อัดที่ค้าง → ถาม "กู้ไฟล์ที่อัดค้างไว้" → เข้าคิวส่งตามปกติ
- หยุดอัด → สร้าง job ในเครื่อง (`id`, course, title, `recorded_at`, pins) → outbox อัปโหลด `ext=m4a`

## 7. Export PDF พร้อมลายมือ
- ทุกหน้า: วาดหน้า PDF แบบ vector (`PDFPage.draw(with:to:)`) แล้ววาดภาพลายมือ (`PKDrawing.image(from:scale: 2)`) ทับตามพิกัดหน้า ด้วย `UIGraphicsPDFRenderer`
- ไฟล์ `Exports/<ชื่อสไลด์> (เขียนแล้ว).pdf` → share sheet (บันทึกลง Files, AirDrop, ส่งต่อแอปอื่น)
- หน้าแนวนอน/หมุน (rotation) และ cropBox ต้องถูกต้อง

## 8. ความปลอดภัย / ความเป็นส่วนตัว
- token อยู่ใน Keychain (`kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly` เพื่อให้อัปโหลดเบื้องหลังได้หลังปลดล็อกครั้งแรก)
- ทุก connection pin fp ก่อนส่ง token; ไม่มีการเชื่อม HTTP ธรรมดา
- Info.plist: `NSMicrophoneUsageDescription`, `NSCameraUsageDescription` (สแกน QR), `NSLocalNetworkUsageDescription` + `NSBonjourServices = [_lecturesum._tcp]`
- ไม่มีข้อมูลส่วนตัวใน repo (team/bundle id อยู่ใน `.local.env`)

## 9. การติดตั้ง (Apple ID ฟรี)
- ครั้งแรก (ผู้ใช้ทำเอง): ลง Xcode 27 → เพิ่ม Apple ID ใน Xcode → จับคู่ iPad ผ่าน Wi-Fi (Devices and Simulators) → เปิด Developer Mode บน iPad → รัน `ipad/install.sh` → Trust ใบรับรองบน iPad
- `install.sh`: หา Xcode/team, `xcodegen generate`, `xcodebuild -allowProvisioningUpdates` build สำหรับเครื่องจริง, `xcrun devicectl device install app` ผ่าน Wi-Fi, บอกวันหมดอายุ
- ทุก 7 วัน: รัน `ipad/install.sh` ซ้ำ ข้อมูลในแอปไม่หาย

## 10. การทดสอบ
- **Kit:** `swift test` บน Mac — unit tests (store, feed apply, reset/epoch, outbox order/remap, ink merge, payload parse) + integration tests กับ Python sync server ตัวจริง (spawn ด้วย `uv run` ใน temp `LECTURE_SUM_HOME`, worker แบบ stub) เปิดด้วย env `LS_INTEGRATION=1`
- **App:** build สำหรับ iOS Simulator ต้องผ่าน, ถ่ายภาพหน้าจอหลักบน Simulator (iPad) ด้วยข้อมูลจาก server ทดสอบ
- **เครื่องจริง (ผู้ใช้ช่วย):** จับคู่ → เห็นวิชา/สไลด์ → เขียนแล้ว Mac เห็นลายมือ → อัด 1 นาทีแล้วได้สรุป → นำเข้า PDF → export PDF

## 11. นอกขอบเขต
- Android/แท็บเล็ตอื่น, iCloud, หลาย Mac, แก้ทรานสคริปต์บน iPad, ดู/แก้ลายมือบนแอป Mac (ทำภายหลัง), ถอดเสียงสด
