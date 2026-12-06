#!/bin/bash
cd "$(dirname "$0")"

if [ -f "data/server.pid" ]; then
  PID="$(cat data/server.pid)"
  echo "Stopping server process $PID..."
  kill "$PID" 2>/dev/null || true
  sleep 1
  kill -9 "$PID" 2>/dev/null || true
  rm -f data/server.pid
fi

echo "LocalCut AI stopped."
