#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$APP_DIR"

echo "========================================================"
echo "  JARVIS v5.5.0 - Linux Setup & First-Run Installer"
echo "========================================================"

PY_CMD=""
for candidate in python3 python; do
  if command -v "$candidate" >/dev/null 2>&1; then
    if "$candidate" -c "import sys; assert sys.version_info >= (3, 10)" >/dev/null 2>&1; then
      PY_CMD="$candidate"
      break
    fi
  fi
done

if [ -z "$PY_CMD" ]; then
  echo "[ERROR] Python 3.10+ is required. Example: sudo apt install python3 python3-venv python3-tk"
  exit 1
fi

if [ ! -d ".venv" ]; then
  echo "[SETUP] Creating virtual environment..."
  "$PY_CMD" -m venv .venv
fi

VENV_PY="$APP_DIR/.venv/bin/python"
echo "[SETUP] Installing core requirements..."
"$VENV_PY" -m pip install --upgrade pip >/dev/null 2>&1 || true
"$VENV_PY" -m pip install -r requirements.txt

echo "[INFO] Optional system packages for GUI orb & offline audio on Debian/Ubuntu:"
echo "       sudo apt install python3-tk portaudio19-dev espeak-ng scrot"
echo "[INFO] To install optional voice/vision/security extras:"
echo "       .venv/bin/pip install -r requirements-optional.txt"

"$VENV_PY" bootstrap.py
"$VENV_PY" main.py --diagnostics || true

# Create desktop launcher entry if ~/.local/share/applications exists
DESKTOP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$DESKTOP_DIR"
cat > "$DESKTOP_DIR/jarvis.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=JARVIS v5
Comment=Voice-first cross-platform AI desktop assistant
Exec=$APP_DIR/start.sh --gui
Path=$APP_DIR
Terminal=false
Categories=Utility;AudioVideo;
EOF

echo "[DONE] Linux setup complete. Run ./start.sh --gui to launch JARVIS."
