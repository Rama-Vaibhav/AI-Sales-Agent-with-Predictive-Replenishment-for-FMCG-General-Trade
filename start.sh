#!/usr/bin/env bash
# Starts the demo with one command: the backend API on port 8000, then the live agent dashboard on
# http://localhost:5173. Ctrl+C stops both.
cd "$(dirname "$0")" || exit 1
ROOT="$PWD"

command -v uv >/dev/null || { echo "Please install uv first: https://docs.astral.sh/uv/getting-started/installation/"; exit 1; }
command -v npm >/dev/null || { echo "Please install Node.js 20 or newer first: https://nodejs.org"; exit 1; }
[ -f .env ] || echo "Note: no .env file, so the agent runs in rule-based mode. INSTRUCTIONS.md explains the keys."

# A copy of this app left running by an earlier start would block the new one, so stop it first.
old=$(ps -Ao pid=,command= | awk -v api="$ROOT/backend/.venv/bin/uvicorn" -v ui="$ROOT/frontend/node_modules/.bin/vite" \
  '$3 == api || $3 == ui { print $1 }')
if [ -n "$old" ]; then
  old="$old $(for pid in $old; do pgrep -P "$pid"; done)"
  echo "Stopping a copy of this app that is still running (PID $(echo $old))..."
  kill $old 2>/dev/null
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    sleep 0.5
    alive=""
    for pid in $old; do kill -0 "$pid" 2>/dev/null && alive="$alive $pid"; done
    [ -z "$alive" ] && break
  done
  [ -n "$alive" ] && kill -9 $alive 2>/dev/null
fi

for port in 8000 5173; do
  if (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null; then
    echo "Port $port is in use by another program. Close that program, then run ./start.sh again."
    exit 1
  fi
done

echo "Checking dependencies (the first run installs them, which takes a few minutes)..."
(cd backend && uv sync --quiet) || exit 1
[ -d frontend/node_modules ] || (cd frontend && npm install) || exit 1

API_PID=""
stop_backend() {
  if [ -n "$API_PID" ] && kill -0 "$API_PID" 2>/dev/null; then
    kill "$API_PID" 2>/dev/null
    wait "$API_PID" 2>/dev/null
  fi
}
trap stop_backend EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

echo "Starting the backend on http://localhost:8000 ..."
(cd backend && exec "$ROOT/backend/.venv/bin/uvicorn" app.main:create_app --factory --port 8000 --no-access-log) &
API_PID=$!
until curl -fs --max-time 2 -o /dev/null http://127.0.0.1:8000/api/health; do
  kill -0 "$API_PID" 2>/dev/null || { echo "The backend stopped while starting. The error is above."; exit 1; }
  sleep 0.5
done

echo
echo "Backend ready. Starting the dashboard: open http://localhost:5173 in Chrome and allow the microphone."
echo "Press Ctrl+C here to stop everything."
echo
cd frontend && npm run dev
