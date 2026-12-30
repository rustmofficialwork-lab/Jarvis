#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

echo "========================================================"
echo "  JARVIS v5.9.1 - Self-Healing Multi-Agent Voice Assistant"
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
  echo "[ERROR] Python 3.10+ is required. Install Python and re-run ./start.sh"
  exit 1
fi

if [ ! -d ".venv" ]; then
  echo "[SETUP] Creating .venv..."
  "$PY_CMD" -m venv .venv || true
fi

if [ -x ".venv/bin/python" ]; then
  RUN_PY=".venv/bin/python"
else
  RUN_PY="$PY_CMD"
fi

"$RUN_PY" bootstrap.py || true
exec "$RUN_PY" -m core.supervisor "$@"
