#!/usr/bin/env bash
# Lecture Sum installer — curl -fsSL .../install.sh | bash   (--uninstall to remove)
set -euo pipefail

PREFIX="${LECTURE_SUM_PREFIX:-$HOME/Library/Application Support/LectureSum}"
REPO="${LECTURE_SUM_REPO:-https://github.com/Iliketoeatsalmon/lecture-sum.git}"
BRANCH="${LECTURE_SUM_BRANCH:-main}"
APPS_DIR="${LECTURE_SUM_APPS_DIR:-$HOME/Applications}"
APP_ROOT="$PREFIX/app"
BIN="$HOME/.local/bin/lecture-sum"

if [ "${1:-}" = "--uninstall" ]; then
  rm -rf "$APP_ROOT" "$APPS_DIR/Lecture Sum.app"
  if [ -L "$BIN" ]; then
    case "$(readlink "$BIN")" in "$APP_ROOT"/*) rm -f "$BIN" ;; esac
  elif [ -f "$BIN" ] && grep -q "lecture_sum.py\|lecture-sum" "$BIN" 2>/dev/null; then
    rm -f "$BIN"
  fi
  echo "ถอนการติดตั้งแล้ว"
  echo "เก็บข้อมูลและไฟล์เสียงของคุณไว้ ไม่ได้ลบ (ข้อมูลอยู่ใน: $PREFIX)"
  exit 0
fi

# 1
if [ "$(uname -s)" != "Darwin" ] || [ "$(uname -m)" != "arm64" ]; then
  echo "ต้องใช้ Mac ชิป Apple Silicon (M1 ขึ้นไป) เท่านั้น" >&2
  exit 1
fi

# 2
if ! command -v ffmpeg >/dev/null 2>&1; then
  if command -v brew >/dev/null 2>&1; then
    echo "กำลังติดตั้ง ffmpeg..."
    brew install ffmpeg </dev/null
  else
    echo "ไม่พบ ffmpeg และ Homebrew — ติดตั้ง Homebrew ก่อนจาก https://brew.sh แล้วรันคำสั่งนี้ใหม่" >&2
    exit 1
  fi
fi

# 3
export PATH="$HOME/.local/bin:$PATH"
if ! command -v uv >/dev/null 2>&1; then
  echo "กำลังติดตั้ง uv..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
fi

# 4
mkdir -p "$PREFIX"
if [ -d "$APP_ROOT/.git" ]; then
  echo "อัปเดตโค้ด..."
  git -C "$APP_ROOT" remote set-url origin "$REPO" </dev/null
  git -C "$APP_ROOT" fetch --depth 1 origin "$BRANCH" </dev/null
  git -C "$APP_ROOT" reset --hard FETCH_HEAD </dev/null
else
  echo "ดาวน์โหลดโค้ด..."
  git clone --depth 1 --branch "$BRANCH" "$REPO" "$APP_ROOT" </dev/null
fi

# 5
echo "ติดตั้งไลบรารี (ครั้งแรกอาจนาน)..."
uv sync --project "$APP_ROOT" --no-dev </dev/null

# 6
mkdir -p "$APPS_DIR"
bash "$APP_ROOT/packaging/build_app.sh" "$APP_ROOT" "$APPS_DIR" </dev/null

# 7
mkdir -p "$HOME/.local/bin"
ln -sfn "$APP_ROOT/.venv/bin/lecture-sum" "$BIN"
touch "$HOME/.zshrc"
if ! grep -qE '^[^#]*\.local/bin' "$HOME/.zshrc"; then
  echo 'export PATH="$HOME/.local/bin:$PATH"' >> "$HOME/.zshrc"
  echo "เพิ่ม PATH ใน ~/.zshrc แล้ว — เปิด terminal ใหม่เพื่อใช้คำสั่ง lecture-sum"
fi

# 8
if ! command -v claude >/dev/null 2>&1; then
  echo "เตือน: ยังไม่พบ Claude Code (คำสั่ง claude) — ต้องติดตั้งและล็อกอินก่อนถึงจะสรุปได้"
fi
echo "ติดตั้งเสร็จ ✅ เปิด Lecture Sum จาก Launchpad หรือ ~/Applications"
echo "ต้องมี Claude Code ที่ล็อกอินแล้ว (https://claude.com/claude-code) เพื่อสรุปโน้ต"
