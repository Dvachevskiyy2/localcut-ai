#!/bin/bash
set -e
cd "$(dirname "$0")"

echo "============================================"
echo "  LocalCut AI - installation"
echo "============================================"

PYTHON=""
for candidate in python3.13 python3.12 python3.11 python3; do
  if command -v "$candidate" >/dev/null 2>&1; then
    PYTHON="$candidate"
    break
  fi
done

if [ -z "$PYTHON" ]; then
  echo "[ERROR] Python 3.11-3.13 not found. Install it from https://www.python.org/downloads/"
  read -r -p "Press Enter to exit..."
  exit 1
fi

echo "Using: $PYTHON"
if [ ! -f "backend/.venv/bin/python" ]; then
  "$PYTHON" -m venv backend/.venv
fi

VENVPY="$(pwd)/backend/.venv/bin/python"
"$VENVPY" -m pip install --upgrade pip wheel
"$VENVPY" -m pip install -r backend/requirements.txt

"$VENVPY" - <<'PY'
import sys
sys.path.insert(0, 'backend')
from app.services.ffmpeg_utils import find_ffmpeg
p = find_ffmpeg()
print('FFmpeg binary:', p)
if not p:
    print('[WARN] FFmpeg not found. Install it with: brew install ffmpeg')
PY

if ! command -v npm >/dev/null 2>&1; then
  echo "[ERROR] Node.js / npm not found. Install Node.js 20+ from https://nodejs.org/"
  read -r -p "Press Enter to exit..."
  exit 1
fi

cd frontend
npm install
npm run build
cd ..

if ! command -v ollama >/dev/null 2>&1; then
  echo ""
  echo "[OPTIONAL] Ollama is not installed. The app works with built-in heuristic analysis."
  echo "           For LLM highlight selection: https://ollama.com/download"
fi

echo ""
echo "============================================"
echo "  Installation finished. Run start.command"
echo "============================================"
read -r -p "Press Enter to exit..."
