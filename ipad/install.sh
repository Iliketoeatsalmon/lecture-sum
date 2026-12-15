#!/usr/bin/env bash
# Lecture Sum (iPad) installer — ./ipad/install.sh [--simulator] [--dry-run]
# ติดตั้งแอปลง iPad ด้วย Apple ID ฟรี (หมดอายุทุก 7 วัน รันซ้ำเพื่อต่ออายุ)
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="$HERE/.local.env"
BUILD_DIR="$HERE/build"
SIM_BUNDLE_ID="local.lecturesum.ipad"
MODE="device"
DRY=0
FIRST_INSTALL=0
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

for a in "$@"; do
  case "$a" in
    --simulator) MODE="simulator" ;;
    --dry-run) DRY=1 ;;
    --first-install) FIRST_INSTALL=1 ;;
    -h|--help) echo "ใช้: ipad/install.sh [--simulator] [--dry-run] [--first-install]"; exit 0 ;;
    *) echo "ไม่รู้จักตัวเลือก: $a" >&2; exit 2 ;;
  esac
done

die() { echo "$*" >&2; exit 1; }

if [ "$(uname -s)" != "Darwin" ]; then die "ต้องรันบน Mac เท่านั้น"; fi

# ---------- 1. Xcode ----------
if [ -z "${DEVELOPER_DIR:-}" ]; then
  best=""; best_v="0"
  for app in /Applications/Xcode*.app; do
    [ -d "$app" ] || continue
    v="$(defaults read "$app/Contents/Info" CFBundleShortVersionString 2>/dev/null || echo 0)"
    if python3 -I -c 'import sys
k=lambda v:[int(x) if x.isdigit() else 0 for x in v.split(".")]
sys.exit(0 if k(sys.argv[1])>=k(sys.argv[2]) else 1)' "$v" "$best_v"; then
      best="$app"; best_v="$v"
    fi
  done
  [ -n "$best" ] || die "ไม่พบ Xcode ใน /Applications — ติดตั้ง Xcode จาก App Store ก่อน แล้วรันใหม่"
  export DEVELOPER_DIR="$best/Contents/Developer"
fi
XCODE_APP="${DEVELOPER_DIR%/Contents/Developer}"
XCODE_VER="$(defaults read "$XCODE_APP/Contents/Info" CFBundleShortVersionString 2>/dev/null || echo "?")"
echo "Xcode: $XCODE_VER ($XCODE_APP)"

command -v xcodegen >/dev/null 2>&1 || die "ไม่พบ xcodegen — รัน: brew install xcodegen แล้วรันสคริปต์นี้ใหม่"

SDK_MAJOR="$(xcodebuild -showsdks 2>/dev/null | grep -Eo 'iphoneos[0-9]+' | head -1 | grep -Eo '[0-9]+' || true)"

# ---------- helpers ----------
read_team() {
  local key
  : >"$TMP/xteams"
  for key in IDEProvisioningTeamByIdentifier IDEProvisioningTeams; do
    defaults export com.apple.dt.Xcode - 2>/dev/null | plutil -extract "$key" json -o - - 2>/dev/null >"$TMP/t.json" || continue
    python3 -I - "$TMP/t.json" >>"$TMP/xteams" <<'PY' || true
import json, sys
data = json.load(open(sys.argv[1]))
found = []
def walk(o):
    if isinstance(o, dict):
        if "teamID" in o: found.append(o)
        for v in o.values(): walk(v)
    elif isinstance(o, list):
        for v in o: walk(v)
walk(data)
def score(t):
    s = 0
    if "Personal Team" in str(t.get("teamName", "")): s += 2
    if t.get("isFreeProvisioningTeam") in (1, True): s += 1
    return s
found = [t for t in found if score(t) > 0] or found
found.sort(key=score, reverse=True)
for t in found: print(t["teamID"])
PY
  done
  # ใบรับรอง Apple Development ใน keychain (สำรองเมื่อ key ของ Xcode เปลี่ยนชื่อ)
  security find-certificate -a -c "Apple Development" -p 2>/dev/null >"$TMP/certs.pem" || true
  python3 -I - "$TMP/xteams" "$TMP/certs.pem" <<'PY'
import re, subprocess, sys, datetime
xt = [l.strip() for l in open(sys.argv[1]) if l.strip()]
pem = open(sys.argv[2]).read()
certs = re.findall(r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", pem, re.S)
rows = []
for c in certs:
    r = subprocess.run(["openssl", "x509", "-noout", "-subject", "-startdate"], input=c, capture_output=True, text=True)
    m = re.search(r"OU\s*=\s*([A-Z0-9]{10})", r.stdout)
    d = re.search(r"notBefore=(.*)", r.stdout)
    if not m: continue
    try: t = datetime.datetime.strptime(d.group(1).strip(), "%b %d %H:%M:%S %Y %Z")
    except Exception: t = datetime.datetime.min
    rows.append((t, m.group(1)))
rows.sort(reverse=True)
for _, ou in rows:
    if ou in xt: print(ou); sys.exit(0)
if xt: print(xt[0]); sys.exit(0)
if rows: print(rows[0][1]); sys.exit(0)
sys.exit(1)
PY
}

pick_device() {
  xcrun devicectl list devices --json-output "$TMP/dev.json" >/dev/null 2>&1 || return 1
  python3 -I - "$TMP/dev.json" "${LS_DEVICE:-}" <<'PY'
import json, sys
d = json.load(open(sys.argv[1])); want = sys.argv[2]
out = []
for x in d.get("result", {}).get("devices", []):
    hw, dp, cp = x.get("hardwareProperties", {}), x.get("deviceProperties", {}), x.get("connectionProperties", {})
    if hw.get("deviceType") != "iPad" and "iPad" not in str(hw.get("marketingName", "")): continue
    if cp.get("pairingState") != "paired": continue
    out.append(dict(id=hw.get("udid") or x.get("identifier"), name=dp.get("name", "iPad"),
                    os=str(dp.get("osVersionNumber", "0")), dm=str(dp.get("developerModeStatus") or ""),
                    down=cp.get("tunnelState") == "unavailable", wired=cp.get("transportType") == "wired"))
if want:
    out = [o for o in out if want in (o["id"], o["name"])]
if not out: sys.exit(1)
if any(not o["down"] for o in out): out = [o for o in out if not o["down"]]
if any(o["wired"] for o in out): out = [o for o in out if o["wired"]]
if len(out) > 1:
    print("MULTI", file=sys.stderr)
    for o in out: print(f"  {o['name']}  (id: {o['id']})", file=sys.stderr)
    sys.exit(3)
o = out[0]
print("|".join([o["id"], o["name"], o["os"], o["dm"]]))
PY
}

installed_bundle_id() {
  rm -f "$TMP/apps.json"
  xcrun devicectl device info apps --device "$1" --json-output "$TMP/apps.json" >/dev/null 2>&1 || return 1
  python3 -I - "$TMP/apps.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1])); ids = []
def walk(o):
    if isinstance(o, dict):
        b = o.get("bundleIdentifier")
        if isinstance(b, str) and b.startswith("local.lecturesum.ipad."): ids.append(b)
        for v in o.values(): walk(v)
    elif isinstance(o, list):
        for v in o: walk(v)
walk(d)
if not ids: sys.exit(1)
print(ids[0])
PY
}

thai_date_plus7() {
  python3 -I - <<'PY'
import datetime
m = ["มกราคม","กุมภาพันธ์","มีนาคม","เมษายน","พฤษภาคม","มิถุนายน","กรกฎาคม","สิงหาคม","กันยายน","ตุลาคม","พฤศจิกายน","ธันวาคม"]
d = datetime.date.today() + datetime.timedelta(days=7)
print(f"{d.day} {m[d.month-1]} {d.year+543}")
PY
}

# วันหมดอายุจริงจาก provisioning profile ในแอป (ISO) -> วันที่ไทย
thai_date_from_app() {
  local iso
  iso="$(security cms -D -i "$1/embedded.mobileprovision" 2>/dev/null | plutil -extract ExpirationDate raw -o - - 2>/dev/null)" || return 1
  python3 -I - "$iso" <<'PY'
import datetime, sys
m = ["มกราคม","กุมภาพันธ์","มีนาคม","เมษายน","พฤษภาคม","มิถุนายน","กรกฎาคม","สิงหาคม","กันยายน","ตุลาคม","พฤศจิกายน","ธันวาคม"]
d = datetime.datetime.fromisoformat(sys.argv[1].replace("Z", "+00:00")).astimezone()
print(f"{d.day} {m[d.month-1]} {d.year+543}")
PY
}

# ---------- simulator ----------
if [ "$MODE" = "simulator" ]; then
  xcrun simctl list devices booted -j >"$TMP/sim.json" 2>/dev/null || die "เรียก simctl ไม่ได้ — เช็กว่าติดตั้ง Xcode ครบ"
  SIM_ID="$(python3 -I - "$TMP/sim.json" <<'PY' || true
import json, sys
d = json.load(open(sys.argv[1]))
for devs in d.get("devices", {}).values():
    for x in devs:
        if x.get("state") == "Booted" and "iPad" in x.get("name", ""):
            print(x["udid"]); sys.exit(0)
sys.exit(1)
PY
)"
  if [ -z "$SIM_ID" ]; then
    die "ไม่พบ iPad Simulator ที่เปิดอยู่ — เปิดด้วย: xcrun simctl boot <ชื่อ/ไอดี iPad> หรือเปิดแอป Simulator ก่อน"
  fi
  if [ "$DRY" = 1 ]; then echo "โหมด simulator: พบ iPad Simulator ที่เปิดอยู่ (พร้อม)"; exit 0; fi
  echo "กำลังสร้างโปรเจกต์และ build สำหรับ Simulator (ครั้งแรกอาจนาน)..."
  ( cd "$HERE" && LS_BUNDLE_ID="$SIM_BUNDLE_ID" LS_TEAM="" xcodegen generate >/dev/null )
  if ! ( cd "$HERE" && xcodebuild -project LectureSum.xcodeproj -scheme LectureSum \
        -destination "id=$SIM_ID" -configuration Debug -derivedDataPath "$BUILD_DIR" \
        CODE_SIGN_IDENTITY=- CODE_SIGNING_REQUIRED=YES build >"$TMP/build.log" 2>&1 ); then
    echo "build ไม่ผ่าน — 30 บรรทัดสุดท้าย:" >&2; tail -30 "$TMP/build.log" >&2; exit 1
  fi
  APP="$(ls -d "$BUILD_DIR"/Build/Products/Debug-iphonesimulator/*.app | head -1)"
  xcrun simctl install "$SIM_ID" "$APP"
  xcrun simctl launch "$SIM_ID" "$SIM_BUNDLE_ID" >/dev/null
  echo "ติดตั้งและเปิดแอปบน iPad Simulator แล้ว"
  exit 0
fi

# ---------- 2. Team ----------
TEAM="${LS_TEAM:-}"
if [ -z "$TEAM" ] && [ -f "$ENV_FILE" ]; then
  TEAM="$(grep -E '^LS_TEAM=' "$ENV_FILE" | head -1 | cut -d= -f2- || true)"
fi
if [ -z "$TEAM" ]; then TEAM="$(read_team 2>/dev/null || true)"; fi
TEAM_MSG="ไม่พบ"; [ -n "$TEAM" ] && TEAM_MSG="พบ"

# ---------- 4. Device (ดูก่อน เพื่อ dry-run ได้) ----------
DEV_LINE=""; DEV_RC=0
DEV_LINE="$(pick_device 2>"$TMP/dev.err")" || DEV_RC=$?
if [ "$DEV_RC" = 3 ]; then
  echo "พบ iPad หลายเครื่อง:" >&2; grep -v MULTI "$TMP/dev.err" >&2 || true
  die "เลือกเครื่องด้วย: LS_DEVICE=<ชื่อหรือไอดี> ipad/install.sh"
fi
IFS='|' read -r DEV_ID DEV_NAME DEV_OS DEV_MODE <<<"$DEV_LINE"
DEV_MSG="ไม่พบ"; [ -n "${DEV_ID:-}" ] && DEV_MSG="พบ ($DEV_NAME, iPadOS $DEV_OS)"

if [ "$DRY" = 1 ]; then
  echo "Dry-run:"
  echo "  Xcode: พบ $XCODE_VER (iOS SDK ${SDK_MAJOR:-?})"
  echo "  Team (Apple ID ฟรี): $TEAM_MSG"
  echo "  iPad: $DEV_MSG"
  if [ -n "${DEV_ID:-}" ]; then
    case "${DEV_MODE:-}" in
      enabled) echo "  Developer Mode: เปิดแล้ว" ;;
      "") echo "  Developer Mode: ไม่ทราบสถานะ (อาจยังไม่เปิด — ดูขั้นตอนใน ipad/README.md)" ;;
      *) echo "  Developer Mode: ยังไม่เปิด ($DEV_MODE)" ;;
    esac
    if [ -f "$ENV_FILE" ] && grep -q '^LS_BUNDLE_ID=.' "$ENV_FILE"; then echo "  Bundle ID: มีใน .local.env (ใช้ตัวเดิม)"
    elif installed_bundle_id "$DEV_ID" >/dev/null 2>&1; then echo "  Bundle ID: พบแอปที่ติดตั้งอยู่ (จะใช้ตัวเดิมทับ)"
    else echo "  Bundle ID: ยังไม่มี (จะสร้างจาก Team อัตโนมัติ)"; fi
  fi
  exit 0
fi

if [ -z "$TEAM" ]; then
  cat >&2 <<'MSG'
ยังไม่พบบัญชี Apple ID (Personal Team) ใน Xcode
ทำตามนี้: เปิด Xcode → Settings → Accounts → กด + → Apple ID → ล็อกอิน แล้วรันสคริปต์นี้ใหม่
(ถ้าล็อกอินแล้วแต่ยังไม่พบ: ระบุเองด้วย LS_TEAM=<Team ID 10 ตัวอักษร> ipad/install.sh)
MSG
  exit 1
fi

if [ -z "${DEV_ID:-}" ]; then
  cat >&2 <<'MSG'
ไม่พบ iPad ที่จับคู่ไว้ ทำตามนี้:
  1. เปิด Xcode → Window → Devices and Simulators → เลือก iPad → Pair
     (iPad ต้องอยู่ Wi-Fi เดียวกันและปลดล็อก, ครั้งแรกอาจต้องเสียบสาย)
  2. บน iPad: ตั้งค่า → ความเป็นส่วนตัวและความปลอดภัย → โหมดนักพัฒนา (Developer Mode) → เปิด แล้วรีสตาร์ท
แล้วรันสคริปต์นี้ใหม่
MSG
  exit 1
fi

DEV_MAJOR="${DEV_OS%%.*}"
if [ -n "${SDK_MAJOR:-}" ] && [ "${DEV_MAJOR:-0}" -gt "$SDK_MAJOR" ] 2>/dev/null; then
  # Not fatal: an app built with an older SDK usually installs fine via devicectl
  # (no debugger needed). Set LS_STRICT_SDK=1 to stop here instead.
  if [ "${LS_STRICT_SDK:-0}" = "1" ]; then
    die "iPad ใช้ iPadOS $DEV_OS แต่ Xcode นี้รองรับถึง iOS $SDK_MAJOR — อัปเดต/ติดตั้ง Xcode ใหม่จาก App Store แล้วรันใหม่"
  fi
  echo "⚠️  iPad ใช้ iPadOS $DEV_OS แต่ Xcode นี้รองรับถึง iOS $SDK_MAJOR — จะลองติดตั้งต่อ ถ้าไม่ผ่านให้อัปเดต Xcode"
fi

if [ -n "${DEV_MODE:-}" ] && [ "$DEV_MODE" != "enabled" ]; then
  cat >&2 <<'MSG'
Developer Mode บน iPad ยังไม่เปิด (ต้องเปิดก่อน build ไม่งั้นเสียเวลาเปล่า):
  1. บน iPad: ตั้งค่า → ความเป็นส่วนตัวและความปลอดภัย → โหมดนักพัฒนา (Developer Mode) → เปิด
  2. iPad จะรีสตาร์ท แล้วกด "เปิด" ยืนยัน ใส่รหัสผ่าน
แล้วรันสคริปต์นี้ใหม่
MSG
  exit 1
elif [ -z "${DEV_MODE:-}" ]; then
  echo "⚠️  อ่านสถานะ Developer Mode ไม่ได้ (บางครั้งเพิ่งขึ้นหลังติดตั้งครั้งแรก) — ถ้าติดตั้งไม่ผ่าน ให้เปิด: ตั้งค่า → ความเป็นส่วนตัวและความปลอดภัย → โหมดนักพัฒนา"
fi

# ---------- 3. .local.env ----------
BUNDLE_ID=""
if [ -n "${LS_BUNDLE_ID:-}" ]; then
  BUNDLE_ID="$LS_BUNDLE_ID"   # ตั้งเองชัดๆ ชนะ .local.env (จะบันทึกลง .local.env หลังติดตั้งสำเร็จ)
elif [ -f "$ENV_FILE" ]; then
  BUNDLE_ID="$(grep -E '^LS_BUNDLE_ID=' "$ENV_FILE" | head -1 | cut -d= -f2- || true)"
fi
if [ -z "$BUNDLE_ID" ]; then
  # ไม่มี .local.env: ถามจากแอปที่ติดตั้งอยู่ (ให้ติดตั้งทับ ข้อมูลไม่หาย)
  if BUNDLE_ID="$(installed_bundle_id "$DEV_ID" 2>/dev/null)"; then :
  else
    BUNDLE_ID=""
    if [ -f "$TMP/apps.json" ] && python3 -I -c 'import json,sys; json.load(open(sys.argv[1]))' "$TMP/apps.json" 2>/dev/null; then
      : # อ่านรายการแอปได้ แต่ไม่มี Lecture Sum = ติดตั้งครั้งแรกจริง
    else
      cat >&2 <<'MSG'
⚠️  อ่านรายการแอปบน iPad ไม่ได้ (iPad ล็อกอยู่ หรือการเชื่อมต่อหลุด) และไม่มี .local.env
    ถ้าเคยติดตั้งแอปนี้ด้วยรหัส (Bundle ID) อื่น ข้อมูลเก่าจะอยู่ในแอปเดิม และการ build ด้วยรหัสใหม่จะได้แอปคนละตัวที่ไม่มีข้อมูลเดิม
    ทางเลือก: ปลดล็อก iPad แล้วรันใหม่ / ระบุรหัสเดิม LS_BUNDLE_ID=<รหัสเดิม> ipad/install.sh / หรือยืนยันว่าเป็นการติดตั้งครั้งแรกด้วย --first-install
MSG
      if [ "$FIRST_INSTALL" = 1 ]; then
        echo "ยืนยันด้วย --first-install แล้ว — ใช้รหัสที่คำนวณจาก Team" >&2
      elif [ -t 0 ]; then
        printf 'นี่คือการติดตั้งครั้งแรกจริงๆ ใช่ไหม? [y/N] ' >&2; read -r ans || ans=""
        case "$ans" in y|Y|yes|YES) ;; *) die "ยกเลิก — ปลดล็อก iPad หรือระบุ LS_BUNDLE_ID แล้วรันใหม่" ;; esac
      else
        die "ไม่แน่ใจว่าเป็นการติดตั้งครั้งแรก — ระบุ LS_BUNDLE_ID=<รหัสเดิม> หรือ --first-install"
      fi
    fi
    BUNDLE_ID="local.lecturesum.ipad.$(printf %s "$TEAM" | shasum -a 256 | cut -c1-6)"
  fi
fi
# .local.env จะถูกเขียนหลังติดตั้งสำเร็จเท่านั้น (ขั้น 7)
write_env() {
  printf 'LS_TEAM=%s\nLS_BUNDLE_ID=%s\nLS_EXPIRES=%s\n' "$TEAM" "$BUNDLE_ID" "$1" >"$ENV_FILE"
  chmod 600 "$ENV_FILE"
}

# ---------- 5. Build ----------
echo "กำลังสร้างโปรเจกต์และ build สำหรับ $DEV_NAME (ครั้งแรกอาจใช้เวลาหลายนาที)..."
( cd "$HERE" && LS_TEAM="$TEAM" LS_BUNDLE_ID="$BUNDLE_ID" xcodegen generate >/dev/null )
run_build() {
  ( cd "$HERE" && xcodebuild -project LectureSum.xcodeproj -scheme LectureSum -configuration Release \
      -destination "$1" -allowProvisioningUpdates -allowProvisioningDeviceRegistration \
      DEVELOPMENT_TEAM="$TEAM" PRODUCT_BUNDLE_IDENTIFIER="$BUNDLE_ID" CODE_SIGN_STYLE=Automatic \
      -derivedDataPath "$BUILD_DIR" build >"$TMP/build.log" 2>&1 )
}
if ! run_build "id=$DEV_ID"; then
  if grep -qiE 'Unable to find a destination|not (yet )?supported|requires a (newer|later)|iOS [0-9.]+ is not installed' "$TMP/build.log"; then
    echo "build ตรงรุ่น iPad ไม่ได้ — ลองใหม่แบบ generic iOS device..."
    run_build "generic/platform=iOS" || true
  fi
fi
if ! ls -d "$BUILD_DIR"/Build/Products/Release-iphoneos/*.app >/dev/null 2>&1 || ! grep -q 'BUILD SUCCEEDED' "$TMP/build.log"; then
  echo "build ไม่ผ่าน — 30 บรรทัดสุดท้าย:" >&2
  tail -30 "$TMP/build.log" >&2
  echo >&2
  grep -qE 'You have not agreed to the Xcode license|xcodebuild -runFirstLaunch' "$TMP/build.log" && echo "  - Xcode ยังไม่ยอมรับ license/ติดตั้งส่วนเสริม: รันเอง (ต้องใช้รหัส Mac): sudo xcodebuild -runFirstLaunch" >&2
  grep -qiE 'iOS .* is not installed|platform.*not installed' "$TMP/build.log" && echo "  - ขาด iOS platform: รัน xcodebuild -downloadPlatform iOS" >&2
  grep -qiE 'maximum number of apps|3 apps|too many' "$TMP/build.log" && echo "  - Apple ID ฟรีลงแอปได้สูงสุด 3 แอปต่อ 7 วัน: ลบแอปอื่นที่ติดตั้งผ่าน Xcode ออกก่อน (ห้ามลบ Lecture Sum)" >&2
  cat >&2 <<'MSG'
วิธีแก้ที่พบบ่อย:
  - ยังไม่ได้เพิ่มบัญชี: Xcode → Settings → Accounts → + → Apple ID
  - iPad ยังไม่ลงทะเบียน: เปิด Xcode → Window → Devices and Simulators ให้เห็น iPad แล้วรันใหม่ (ปลดล็อก iPad ไว้)
  - Bundle ID ใช้ไม่ได้ (not available): ถ้าเป็นการติดตั้งครั้งแรก (ยังไม่มีแอปบน iPad) ลอง LS_BUNDLE_ID=local.lecturesum.ipad.<ตัวอักษรอะไรก็ได้> ipad/install.sh — ถ้ามีแอปเดิมอยู่บน iPad ห้ามเปลี่ยน ID และห้ามลบแอป
MSG
  exit 1
fi

# ---------- 6. Install ----------
APP="$(ls -d "$BUILD_DIR"/Build/Products/Release-iphoneos/*.app 2>/dev/null | head -1)"
[ -n "$APP" ] || die "หาไฟล์ .app ที่ build เสร็จไม่เจอใน $BUILD_DIR"
echo "กำลังติดตั้งลง $DEV_NAME..."
if ! xcrun devicectl device install app --device "$DEV_ID" "$APP" >"$TMP/inst.log" 2>&1; then
  tail -20 "$TMP/inst.log" >&2
  die "ติดตั้งไม่สำเร็จ — เช็กว่า iPad ปลดล็อก, เปิด Developer Mode แล้ว และอยู่ Wi-Fi เดียวกับ Mac"
fi
echo "ติดตั้งแล้ว"

if ! xcrun devicectl device process launch --device "$DEV_ID" "$BUNDLE_ID" >"$TMP/launch.log" 2>&1; then
  if grep -qiE 'trust|invalid code signature|profile has not been explicitly trusted|integrity' "$TMP/launch.log"; then
    echo "iPad ยังไม่เชื่อถือบัญชีนักพัฒนา:"
    echo "  บน iPad: ตั้งค่า → ทั่วไป → VPN และการจัดการอุปกรณ์ → เลือกบัญชีนักพัฒนา (Apple ID ของคุณ) → เชื่อถือ แล้วเปิดแอปอีกครั้ง"
  else
    echo "เปิดแอปอัตโนมัติไม่ได้ (ปลดล็อก iPad แล้วแตะไอคอน Lecture Sum เอง):"
    tail -5 "$TMP/launch.log"
  fi
fi

# ---------- 7. Expiry ----------
EXP="$(thai_date_from_app "$APP" 2>/dev/null || true)"
[ -n "$EXP" ] || EXP="$(thai_date_plus7)"
write_env "$EXP"
echo
echo "แอปจะหมดอายุประมาณวันที่ $EXP (Apple ID ฟรีให้ 7 วัน)"
echo "รัน ipad/install.sh ซ้ำก่อนวันนี้ ข้อมูลในแอปไม่หาย"
echo "หมดอายุแล้วห้ามลบแอป ให้รัน ipad/install.sh ติดตั้งทับ — ข้อมูลอยู่ครบ"
