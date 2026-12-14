# iPad Sync Server on the Mac — Design Spec (Sub-project 2)

- วันที่: 2026-12-14 · สถานะ: รอผู้ใช้ตรวจ
- งานใหญ่ทั้งหมด: (1) โฟลเดอร์วิชา + สไลด์ + ชุดทบทวน ✅ merge แล้ว → **(2) spec นี้** → (3) แอป iPad (Swift) → (4) export PDF พร้อมลายมือ
- เป้าหมายของข้อนี้: เตรียม API ทั้งหมดที่แอป iPad ต้องใช้ ปลอดภัยพอที่จะเปิดให้วงเน็ตบ้านและ Tailscale เข้าถึงได้ และทดสอบได้ครบโดยยังไม่ต้องมีแอป iPad (ใช้ Python client จำลองแทน)

## 1. ข้อกำหนดจากผู้ใช้
- iPad ต่อกับ Mac ผ่าน **Wi-Fi บ้าน** หรือ **Tailscale** (Mac มี Tailscale ทำงานอยู่แล้ว มี MagicDNS)
- **AI ทำบน Mac:** iPad ส่งเสียงหรือ PDF มา แล้วรับผลกลับไป
- iPad ต้องใช้งาน offline ได้ แล้ว sync เมื่อต่อ Mac ได้ (ฝั่ง iPad ทำในข้อ 3 ข้อนี้แค่ให้ API รองรับ)
- ใช้ Apple ID ฟรี จึงไม่มี iCloud และไม่มี push notification iPad จึงต้องดึงข้อมูลเอง (poll / long-poll)

## 2. สถาปัตยกรรม
```
UI ของแอป Mac ──► server เดิม 127.0.0.1:<สุ่ม>      (ไม่เปลี่ยน)
iPad ──TLS──────► sync server 0.0.0.0:47820         (เปิดเฉพาะเมื่อผู้ใช้กดเปิด)
                   ├─ ใช้ DB / Catalog / Worker ตัวเดียวกัน (process เดียวกัน)
                   ├─ เข้าได้เฉพาะ /sync/v1/* ที่มี device token
                   └─ ประกาศตัวผ่าน Bonjour  _lecturesum._tcp  ในวง LAN
```
- **แยก listener ออกมา:** server เดิมที่เปิด UI และไม่มีการยืนยันตัวตน ยังผูกกับ 127.0.0.1 เหมือนเดิม ไม่เปิดออกวงเน็ต
- **sync server** เป็น FastAPI app แยก (`lecturesum/sync/`) ใช้ uvicorn อีกตัวใน thread ของ process เดียวกัน
- **ปิดเป็นค่าเริ่มต้น** เปิดได้จากหน้าตั้งค่า และจำสถานะไว้ใน `settings.sync_enabled`

## 3. ความปลอดภัย
- **TLS เสมอ:** ครั้งแรกที่เปิด สร้าง self-signed certificate (EC P-256, อายุ 10 ปี) เก็บใน `paths.home()/sync/` สิทธิ์ไฟล์ 0600 ผ่าน `cryptography`
- **จับคู่ด้วย QR (pairing):**
  1. หน้าตั้งค่าแสดง QR ที่มี `{v:1, hosts:[LAN IP, ชื่อ MagicDNS ของ Tailscale, Tailscale IP], port, fp:<SHA-256 ของ cert>, code:<รหัสจับคู่ 128-bit แบบ base32>}`
  2. **รหัสจับคู่:** ใช้ได้ครั้งเดียว อายุ 10 นาที กด "สร้างใหม่" ได้
  3. iPad สแกน QR → เชื่อม TLS และตรวจว่า cert ตรงกับ `fp` (pin) → `POST /sync/v1/pair {code, device_name, device_id}` → ได้ `token` (random 256-bit) กลับมา
  4. **ที่เก็บ token:** Mac เก็บเฉพาะ SHA-256 ของ token ในตาราง `devices(id, name, token_hash, created_at, last_seen, revoked)` ส่วน iPad เก็บ token ใน Keychain
- **ทุก request ต้องมี** `Authorization: Bearer <token>` ถ้าผิดหรืออุปกรณ์ถูกเพิกถอนแล้ว → 401 เปรียบเทียบแบบ constant-time
- **จำกัดการเดารหัส:** `/pair` ผิด 5 ครั้งใน 10 นาที → ปิด pairing จนกว่าผู้ใช้จะสร้างรหัสใหม่
- **ไม่ให้ไฟล์โดยตรง:** sync server ส่งไฟล์ให้ด้วย id เท่านั้น ไม่มี endpoint ที่รับ path
- **ขนาดสูงสุด:** เสียง 2 GB, PDF 200 MB, ลายมือ 5 MB ต่อหน้า
- **หน้าตั้งค่า "อุปกรณ์":** มีรายการ iPad ที่จับคู่แล้ว (ชื่อ, ใช้ล่าสุด) พร้อมปุ่ม **เพิกถอน** และสวิตช์เปิด/ปิด sync server

## 4. โมเดล sync
- **change log ด้วย SQLite trigger:** ตาราง `changes(seq INTEGER PRIMARY KEY AUTOINCREMENT, entity TEXT, entity_id TEXT, op TEXT, at TEXT)` มี trigger AFTER INSERT/UPDATE/DELETE บน `courses`, `documents`, `jobs`, `pins`, `ink` เขียน log อัตโนมัติ ไม่ต้องแก้โค้ดเดิมทุกจุด
  - แถวที่ถูกลบจะเหลือ op=`delete` เป็น tombstone ให้ iPad รู้ว่าต้องลบ
- **cursor = `seq`:** ไม่พึ่งเวลา จึงไม่มีปัญหา timezone
- **`GET /sync/v1/changes?since=<seq>&limit=500`:** คืน `{cursor, more, items:[{entity, id, op, data}]}` โดย `data` เป็นสถานะล่าสุดของ entity นั้น ถ้ามีการแก้ entity เดียวหลายครั้ง ส่งครั้งเดียวด้วยสถานะล่าสุด
  - jobs ไม่รวม segments ใช้ `segment_count` แทน ส่วน documents ไม่รวม `pack_md`
- **epoch / reset / server_time:** `meta.sync_epoch` เป็นค่าสุ่มที่สร้างครั้งเดียวต่อฐานข้อมูล `/hello` และทุก response ของ `/changes` ส่ง `epoch` และ `server_time` (ISO มี timezone offset) กลับมา ถ้า `since` มากกว่า seq ล่าสุด (หรือเก่ากว่า log ที่เก็บไว้) server ตอบ `{reset:true, cursor:0, more:true, items:[]}` iPad ต้องล้างสำเนาในเครื่องแล้วดึงใหม่ตั้งแต่ 0 และถ้า `epoch` ต่างจากที่จำไว้ให้ทำแบบเดียวกัน
- **ข้อควรรู้สำหรับ iPad:**
  - ลายมือ: ห้ามใช้ DELETE เพื่อ "ลบ" ให้ PUT drawing ว่างแทน (เพื่อให้ last-writer-wins ทำงานข้ามเครื่อง)
  - id remap: course ชื่อซ้ำ → 409 `{id}` ของที่มีอยู่ ให้ iPad เปลี่ยนไปใช้ id นั้น; document ซ้ำ sha ในวิชาเดียวกัน → `duplicate:true` พร้อม id ของที่มีอยู่ (ต่างจากที่ส่ง)
  - ต้องสร้าง course ก่อนเสมอ แล้วจึงส่ง document/job ของวิชานั้น
  - feed ของ ink ใช้ id `<doc_id>:<page>` ให้แยกที่ `:` ตัวสุดท้าย
  - ลูกของ course ที่ archive ยังเป็น live ใน feed ให้ iPad กรองเองฝั่ง client
  - payload ของ sync ไม่มีฟิลด์ที่เก่าง่าย (`course_name` ของ document, `lecture_count`/`document_count` ของ course) ให้คำนวณจาก `course_id` เอง
  - ลบ document จะลบ ink ของมันด้วย (tombstone ทั้งสองแบบใน feed); `X-Updated-At` ที่เกิน server time เกิน 1 วัน → 422
- **long-poll:** `GET /sync/v1/changes?since=N&wait=25` ถ้ายังไม่มีอะไรใหม่ server รอได้สูงสุด 25 วินาที หรือจนกว่าจะมีการเปลี่ยนแปลง (ใช้ `events` เดิม) ทำให้ iPad เห็นสถานะ "กำลังถอดเสียง 45%" แบบเกือบเรียลไทม์โดยไม่ต้องมี push
- **ดึงรายละเอียด:**
  - `GET /sync/v1/jobs/{id}`: รวม segments, summary_md, pins
  - `GET /sync/v1/documents/{id}`: รวม pack_md
  - `GET /sync/v1/documents/{id}/file`: PDF แบบรองรับ Range
  - `GET /sync/v1/jobs/{id}/audio`: เสียง แบบรองรับ Range ใช้เมื่อ iPad อยากเปิดฟัง
- **ส่งจาก iPad:** ทุก create รับ `id` ที่ iPad สร้างเอง (12-hex) เพื่อให้ retry ได้โดยไม่สร้างซ้ำ ถ้า id มีอยู่แล้วและเป็นของเดียวกัน → 200 คืนของเดิม
  - `POST /sync/v1/courses {id, name, color}`
  - `POST /sync/v1/courses/{id}/documents` (multipart + `id`)
  - **อัปโหลดไฟล์ใหญ่แบบต่อได้ (job เสียง และ PDF ใหญ่):** `PUT /sync/v1/uploads/{upload_id}?offset=N` ส่ง body ทั้งก้อน (สตรีมลงไฟล์ `.part` ตรงๆ ไม่มีเพดานต่อ request เพดานรวม 2 GB → 413) เหมาะกับ iOS background URLSession ถ้าหลุดกลางทาง byte ที่เขียนแล้วยังอยู่ ให้ `GET /sync/v1/uploads/{id}` ดู offset แล้วส่งต่อ ถ้า offset ไม่ตรง → 409 `{offset}` ถ้ามีคำขอเขียน/finish ของ upload เดียวกันอยู่ → 409 `{detail:"busy", offset}` จากนั้น `POST /sync/v1/uploads/{id}/finish` ด้วย `{kind:"job", id, course_id, title, type, lang, recorded_at, ext, pins[]}` (เข้าคิวถอดเสียงเดิม) หรือ `{kind:"document", id, course_id, title?}` (นำเข้า PDF ด้วยตัวตรวจ/กฎซ้ำเดียวกับ multipart) ทำให้เสียง 4 ชม. (~200 MB) ส่งต่อได้ถ้าเน็ตหลุด
  - `POST /sync/v1/documents/{id}/pack`: สั่งสรุป
- **ลายมือ (เตรียมไว้ให้ข้อ 3–4):**
  - ตาราง `ink(doc_id, page, data BLOB, updated_at, device_id, PRIMARY KEY(doc_id, page))`
  - `PUT /sync/v1/documents/{id}/ink/{page}` body = ข้อมูลลายมือแบบ opaque (PencilKit `PKDrawing.dataRepresentation()`) และ header `X-Updated-At`
  - **ชนกัน (last-writer-wins):** ถ้า `X-Updated-At` เก่ากว่าของที่มี → 409 พร้อมของล่าสุด
  - `GET /sync/v1/documents/{id}/ink` คืนรายการหน้า, `GET …/ink/{page}` คืนข้อมูลลายมือ
- **jobs ได้ `updated_at`:** เพิ่มคอลัมน์ และให้ `DB.update` อัปเดตค่านี้ทุกครั้ง แก้ปัญหาที่ final review ของข้อ 1 ชี้ไว้

## 5. การค้นหา Mac (Discovery)
- **QR มีหลาย host:** iPad ลองตามลำดับ (LAN → MagicDNS → Tailscale IP) แล้วจำตัวที่ใช้ได้
- **Bonjour:** ประกาศ `_lecturesum._tcp` พร้อม TXT `fp=<fingerprint>` ใช้ `zeroconf` ทำให้ IP ใน LAN ที่เปลี่ยนไม่เป็นปัญหา
- **`GET /sync/v1/hello`:** เรียกได้โดยไม่มี token คืน `{name: "Lecture Sum", version, fp}` ใช้ทดสอบการเชื่อมต่อ

## 6. หน้าตาฝั่ง Mac
- **หน้าตั้งค่า "อุปกรณ์ (iPad)":**
  - สวิตช์เปิด sync และสถานะ (ฟังอยู่ที่ไหน: LAN IP / Tailscale)
  - ปุ่ม "จับคู่ iPad ใหม่" แสดง QR (สร้างฝั่ง server ด้วย `segno` เป็น SVG) พร้อมนับถอยหลัง 10 นาที
  - รายการอุปกรณ์และปุ่มเพิกถอน
- **macOS firewall:** ครั้งแรกที่ฟังพอร์ต macOS อาจถามว่า "อนุญาตให้รับการเชื่อมต่อเข้ามา?" ผู้ใช้ต้องกด Allow (บอกไว้ใน UI)

## 7. การทดสอบ
- **pytest:**
  - TLS cert สร้างครั้งเดียว และ fingerprint คงที่
  - pairing: สำเร็จ / รหัสหมดอายุ / ใช้ซ้ำ / ผิดเกิน 5 ครั้ง
  - token: ถูก / ผิด / ถูกเพิกถอน
  - changes feed: insert/update/delete → tombstone, ส่ง entity เดียวครั้งเดียว, cursor, long-poll ตื่นเมื่อมี event
  - create ด้วย client id ซ้ำ → ไม่สร้างซ้ำ
  - อัปโหลดต่อได้ (offset ผิด → 409 พร้อม offset ที่ถูก)
  - ลายมือ last-writer-wins
  - route ใน `/sync/v1` ทุกตัว (ยกเว้น hello และ pair) ต้องการ token
- **ทดสอบจริงด้วย `tools/sync_client.py`** (Python, pin fingerprint): จับคู่ด้วยรหัสจาก Mac จริง → ดึง changes → อัปโหลดเสียงแบบต่อได้ → รอจนถอดเสียงเสร็จผ่าน long-poll → ดาวน์โหลด PDF → PUT ลายมือ ทดสอบทั้งผ่าน IP ใน LAN และชื่อ Tailscale
- **ตัวนี้ใช้ต่อในข้อ 3** เป็น reference client สำหรับเทียบพฤติกรรมของแอป Swift

## 8. นอกขอบเขต
- แอป iPad (ข้อ 3)
- เปิดเสียงแบบ stream ตอนอัด
- การทำงานหลายผู้ใช้
- เปิดให้เข้าจากอินเทอร์เน็ตตรงๆ (ใช้ Tailscale แทน)
