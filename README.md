# lecture-sum

ถอดเสียงไฟล์บันทึกเสียงในเครื่อง (mlx-whisper) → สรุปด้วย `claude` CLI → เขียนโน้ต 2 ไฟล์ลง Obsidian (สรุป + transcript)

## ติดตั้ง

```bash
./install.sh
source ~/.zshrc   # หรือเปิด terminal ใหม่
```

สิ่งที่ต้องมี: ffmpeg/ffprobe (`brew install ffmpeg`) และ `claude` CLI ที่ล็อกอินแล้ว

## ใช้งาน

```bash
lecture-sum ~/Downloads/lec5.m4a --course CS101 --title "Lecture 5 Inverter"
lecture-sum meeting.m4a --type meeting
lecture-sum idea.m4a --type memo --lang th
lecture-sum lec.m4a --no-summary        # ถอดเสียงอย่างเดียว
```

## ตัวเลือก

| ตัวเลือก | ความหมาย | ค่าเริ่มต้น |
|---|---|---|
| `--type` | lecture / meeting / memo | lecture |
| `--course` | ชื่อวิชา (จับคู่กับโฟลเดอร์ใน `Lectures/` แบบ partial ไม่สนตัวพิมพ์) | - |
| `--title` | ชื่อโน้ต | ชื่อไฟล์เสียง |
| `--lang` | ภาษา เช่น en, th | auto (ตรวจเอง) |
| `--vault` | path ของ vault | `$LECTURE_SUM_VAULT` → `vault_path` ใน `settings.json` (ถ้าไม่มีสักอย่างจะ error) |
| `--model` | โมเดล claude | sonnet |
| `--whisper-model` | โมเดล whisper | mlx-community/whisper-large-v3-turbo |
| `--no-summary` | ไม่สรุป เขียนแค่ transcript | - |
| `--force-transcribe` | ไม่ใช้แคช ถอดเสียงใหม่ | - |

## โน้ตไปอยู่ที่ไหน

- lecture + `--course`: `Lectures/<โฟลเดอร์วิชา>/Lectures/` (ถ้าไม่มีโฟลเดอร์จะสร้างใหม่)
- lecture ไม่ระบุวิชา: `Lectures/`
- meeting: `Meetings/`
- memo: `Voice Memos/`

ชื่อโฟลเดอร์ข้างบนคือค่าเริ่มต้น เปลี่ยนได้ใน `settings.json`

## settings.json

ตำแหน่ง: `$LECTURE_SUM_HOME/settings.json` หรือ `~/Library/Application Support/LectureSum/settings.json`

ลำดับหา vault: `--vault` → `LECTURE_SUM_VAULT` → `vault_path` ในไฟล์นี้

```json
{
  "vault_path": "/path/to/your/vault",
  "folders": {"lecture": "Lectures", "meeting": "Meetings", "memo": "Voice Memos"}
}
```

ชื่อไฟล์: `YYYY-MM-DD ชื่อ.md` และ `YYYY-MM-DD ชื่อ - transcript.md` (ถ้าซ้ำจะต่อ `(2)`, `(3)` ไม่ทับของเดิม)

แคช transcript อยู่ที่ `~/Library/Caches/lecture-sum/` (เปลี่ยนได้ด้วย `LECTURE_SUM_CACHE`)

## แก้ปัญหา

- **ถอดเสียงออกมาเป็นภาษาผิด/มั่ว**: ระบุภาษาเองด้วย `--lang en` หรือ `--lang th` (ค่า auto อาจตรวจผิดถ้าช่วงต้นเงียบ)
- **สรุปไม่สำเร็จ / timeout**: transcript ถูกเขียนไว้แล้ว รันคำสั่งเดิมซ้ำได้เลย จะใช้แคชไม่ต้องถอดเสียงใหม่
- **ไม่พบ `claude`**: เช็ก `which claude` และลอง `claude` ใน terminal ให้ล็อกอินก่อน
- **พบหลายโฟลเดอร์วิชา**: ระบุ `--course` ให้เฉพาะเจาะจงขึ้น
- **ได้ transcript ที่มีบรรทัดขยะ**: โปรแกรมกรองจุด/คำซ้ำให้แล้ว ถ้ายังเจอให้ลอง `--force-transcribe`

## ทดสอบ

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
```
