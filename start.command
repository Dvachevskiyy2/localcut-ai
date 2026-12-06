#!/bin/bash
set -e
cd "$(dirname "$0")"

URL="http://127.0.0.1:8765"

if [ ! -f "backend/.venv/bin/python" ]; then
  echo "Run install.command first."
  read -r -p "Press Enter to exit..."
  exit 1
fi

if [ ! -f "frontend/dist/index.html" ]; then
  echo "Building frontend..."
  (cd frontend && npm install && npm run build)
fi

if [ -f "data/server.pid" ]; then
  OLD_PID="$(cat data/server.pid)"
  if kill -0 "$OLD_PID" 2>/dev/null; then
    echo "Server is already running."
    open "$URL" 2>/dev/null || true
    exit 0
  fi
  rm -f data/server.pid
fi

mkdir -p data/logs
echo "Starting local server..."
nohup backend/.venv/bin/python run.py > data/logs/server.out.log 2>&1 &
echo $! > data/server.pid

echo "Waiting for the server..."
for i in $(seq 1 120); do
  if curl -sf "$URL/api/health" >/dev/null 2>&1; then
    echo "Ready: $URL"
    open "$URL" 2>/dev/null || true
    exit 0
  fi
  sleep 0.5
done

echo "[ERROR] Server did not start. See data/logs/server.out.log"
read -r -p "Press Enter to exit..."
exit 1
