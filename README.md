# Lecture Sum

> Record or import a class lecture or meeting, transcribe it locally, and get clean study notes from Claude — all in a Mac app.

![Lecture Sum](docs/design/screenshot.png)

แอป Mac สำหรับอัดเสียงคลาส/ประชุม (หรือเอาไฟล์เสียงมาใส่) ถอดเสียงในเครื่อง แล้วให้ Claude สรุปเป็นโน้ตอ่านง่าย

## สิ่งที่ต้องมี

- Mac ชิป Apple Silicon (M1 ขึ้นไป), macOS 13+
- [Claude Code](https://claude.com/claude-code) ที่ล็อกอินไว้แล้ว (ใช้สรุปโน้ต)
- พื้นที่ว่างประมาณ 2 GB สำหรับโมเดลถอดเสียง (โหลดครั้งแรก)

## ติดตั้ง

```bash
curl -fsSL https://raw.githubusercontent.com/Iliketoeatsalmon/lecture-sum/main/install.sh | bash
```

เสร็จแล้วเปิด **Lecture Sum** จาก Launchpad หรือโฟลเดอร์ `~/Applications`

## อัปเดต

รันคำสั่งติดตั้งด้านบนซ้ำอีกครั้ง

หมายเหตุ: การอัปเดตจะรีเซ็ตสิ่งที่แก้เองในโฟลเดอร์ติดตั้ง · ถ้า `~/.zprofile` มีคำสั่งที่ค้าง (blocking) แอปจะเปิดช้าลง

## ถอนการติดตั้ง

```bash
curl -fsSL https://raw.githubusercontent.com/Iliketoeatsalmon/lecture-sum/main/install.sh | bash -s -- --uninstall
```

ลบแค่ตัวแอป ข้อมูลและไฟล์เสียงของคุณยังอยู่

## ข้อมูลเก็บที่ไหน

- ข้อมูลแอป: `~/Library/Application Support/LectureSum`
- ไฟล์เสียง: โฟลเดอร์ที่ตั้งค่าเองได้ในแอป

## ใช้ผ่าน command line

```bash
lecture-sum <ไฟล์เสียง> [--type lecture|meeting|memo] [--course ชื่อวิชา]
lecture-sum app   # เปิดหน้าต่างแอป
```

## แอป iPad

อ่านโน้ตและฟังเสียงบน iPad ได้ ติดตั้งผ่าน Xcode ด้วย Apple ID ฟรี (ต่ออายุทุก 7 วัน) ดูขั้นตอนที่ [ipad/README.md](ipad/README.md)

## ความเป็นส่วนตัว

ไฟล์เสียงอยู่ในเครื่องคุณเท่านั้น ส่งแค่ข้อความถอดเสียงให้ Claude ผ่าน Claude Code ของคุณเอง

## Roadmap

- Phase 2: ถาม AI เกี่ยวกับคลาส, กำหนดส่ง, ค้นหา
- Phase 3: flashcard
- Phase 4: รองรับ Windows
- Phase 5: แท็บเล็ต (iPad/Android)
- Phase 6: PDF สไลด์ + เขียนด้วยปากกาผูกกับเวลาเสียง
