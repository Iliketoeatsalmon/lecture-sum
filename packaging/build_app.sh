#!/usr/bin/env bash
# usage: build_app.sh <app_root> <dest_dir>
set -euo pipefail
APP_ROOT="${1:?usage: build_app.sh <app_root> <dest_dir>}"
DEST="${2:?usage: build_app.sh <app_root> <dest_dir>}"
APP="$DEST/Lecture Sum.app"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

VERSION="$(sed -n 's/^version *= *"\(.*\)"/\1/p' "$APP_ROOT/pyproject.toml" | head -1)"
VERSION="${VERSION:-0.1.0}"

mkdir -p "$DEST"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

# icon
"$APP_ROOT/.venv/bin/python" "$APP_ROOT/packaging/make_icon.py" "$TMP/icon.png" 1024
SET="$TMP/AppIcon.iconset"
mkdir -p "$SET"
mk() { sips -z "$1" "$1" "$TMP/icon.png" --out "$SET/$2" >/dev/null; }
mk 16 icon_16x16.png;      mk 32 icon_16x16@2x.png
mk 32 icon_32x32.png;      mk 64 icon_32x32@2x.png
mk 128 icon_128x128.png;   mk 256 icon_128x128@2x.png
mk 256 icon_256x256.png;   mk 512 icon_256x256@2x.png
mk 512 icon_512x512.png;   mk 1024 icon_512x512@2x.png
iconutil -c icns "$SET" -o "$APP/Contents/Resources/AppIcon.icns"

# plist
sed "s/@VERSION@/$VERSION/g" "$APP_ROOT/packaging/Info.plist.in" > "$APP/Contents/Info.plist"

# run.sh: the real launch logic (login-shell PATH + fallbacks)
cat > "$APP/Contents/Resources/run.sh" <<LAUNCH
#!/bin/bash
LOGIN_PATH="\$(/bin/zsh -lc 'printf %s "\$PATH"' 2>/dev/null || true)"
export PATH="\${LOGIN_PATH:+\$LOGIN_PATH:}/opt/homebrew/bin:/usr/local/bin:\$HOME/.local/bin:\$PATH"
exec "$APP_ROOT/.venv/bin/lecture-sum" app
LAUNCH
chmod +x "$APP/Contents/Resources/run.sh"

# MacOS/LectureSum: compiled launcher that spawns run.sh and waits (mic permission goes to this app)
if command -v clang >/dev/null 2>&1 && clang -O2 -mmacosx-version-min=13.0 \
    -o "$APP/Contents/MacOS/LectureSum" "$APP_ROOT/packaging/launcher.c"; then
  :
else
  echo "เตือน: ไม่มี clang/คอมไพล์ไม่สำเร็จ — ใช้ launcher แบบ bash แทน; อัดเสียงในแอปอาจไม่ได้สิทธิ์ไมโครโฟน" >&2
  cp "$APP/Contents/Resources/run.sh" "$APP/Contents/MacOS/LectureSum"
fi
chmod +x "$APP/Contents/MacOS/LectureSum"

codesign --force --deep -s - "$APP" 2>/dev/null || echo "เตือน: ลงชื่อ (codesign) ไม่สำเร็จ แต่แอปยังใช้ได้" >&2
echo "สร้างแอปแล้ว: $APP"
