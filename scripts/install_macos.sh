#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$APP_DIR"

echo "========================================================"
echo "  JARVIS v5.5.0 - macOS Setup & First-Run Installer"
echo "========================================================"

if ! command -v python3 >/dev/null 2>&1; then
  echo "[ERROR] Python 3.10+ is required. Install with: brew install python python-tk"
  exit 1
fi

python3 -c "import sys; assert sys.version_info >= (3, 10)" || {
  echo "[ERROR] Python 3.10+ is required."
  exit 1
}

if [ ! -d ".venv" ]; then
  echo "[SETUP] Creating virtual environment..."
  python3 -m venv .venv
fi

VENV_PY="$APP_DIR/.venv/bin/python"
"$VENV_PY" -m pip install --upgrade pip >/dev/null 2>&1 || true
"$VENV_PY" -m pip install -r requirements.txt

echo "[INFO] Optional macOS extras:"
echo "       brew install portaudio python-tk"
echo "       .venv/bin/pip install -r requirements-optional.txt"
echo "[INFO] On first voice use, grant Microphone permission in System Settings > Privacy & Security."

"$VENV_PY" bootstrap.py
"$VENV_PY" main.py --diagnostics || true

echo "[DONE] macOS setup complete. Run ./start.sh --gui to launch JARVIS."
