#!/usr/bin/env bash
# Start GridFlow locally. First run creates a virtualenv and installs dependencies.
# If a previous GridFlow server is already running on the port, it is stopped
# first so you always get the latest code. Set GRIDFLOW_NO_RESTART=1 to keep an
# existing server instead.
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -d .venv ]; then
  python3 -m venv .venv
  .venv/bin/pip install --upgrade pip >/dev/null
  .venv/bin/pip install -r requirements.txt
fi

PORT="${PORT:-8765}"

# Free the port if a previous GridFlow instance is holding it.
pids="$(lsof -ti "tcp:${PORT}" -sTCP:LISTEN 2>/dev/null || true)"
if [ -n "${pids}" ]; then
  if [ "${GRIDFLOW_NO_RESTART:-0}" = "1" ]; then
    echo "Port ${PORT} is already in use. GridFlow may already be running at http://127.0.0.1:${PORT}" >&2
    exit 1
  fi
  for pid in ${pids}; do
    # Only stop our own GridFlow server, never an unrelated program on the port.
    if ps -p "${pid}" -o command= 2>/dev/null | grep -q "gridflow.server:app"; then
      echo "Stopping the previous GridFlow server (pid ${pid})…"
      kill "${pid}" 2>/dev/null || true
    else
      echo "Port ${PORT} is used by another program (pid ${pid}), not GridFlow." >&2
      echo "Stop it, or start GridFlow on a different port with:  PORT=8766 ./run.sh" >&2
      exit 1
    fi
  done
  # Wait briefly for the port to be released.
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    lsof -ti "tcp:${PORT}" -sTCP:LISTEN >/dev/null 2>&1 || break
    sleep 0.3
  done
fi

echo "GridFlow running at http://127.0.0.1:${PORT}"
exec .venv/bin/uvicorn gridflow.server:app --host 127.0.0.1 --port "${PORT}" "$@"
