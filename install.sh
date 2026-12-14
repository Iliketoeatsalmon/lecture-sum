#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[ -d "$DIR/.venv" ] || python3 -m venv "$DIR/.venv"
"$DIR/.venv/bin/pip" install -q -r "$DIR/requirements.txt"
mkdir -p "$HOME/.local/bin"
BIN="$HOME/.local/bin/lecture-sum"
cat > "$BIN" <<WRAP
#!/usr/bin/env bash
exec "$DIR/.venv/bin/python" "$DIR/lecture_sum.py" "\$@"
WRAP
chmod +x "$BIN"
touch "$HOME/.zshrc"
if ! grep -qE '^[^#]*\.local/bin' "$HOME/.zshrc"; then
  echo 'export PATH="$HOME/.local/bin:$PATH"' >> "$HOME/.zshrc"
  echo "เพิ่ม PATH ใน ~/.zshrc แล้ว — เปิด terminal ใหม่หรือรัน: source ~/.zshrc"
fi
echo "ติดตั้งเสร็จ: $BIN"
