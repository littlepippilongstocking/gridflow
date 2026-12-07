#!/usr/bin/env bash
# Start GridFlow locally. First run creates a virtualenv and installs dependencies.
set -euo pipefail
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  python3 -m venv .venv
  .venv/bin/pip install --upgrade pip >/dev/null
  .venv/bin/pip install -r requirements.txt
fi
PORT="${PORT:-8765}"
echo "GridFlow running at http://127.0.0.1:${PORT}"
exec .venv/bin/uvicorn gridflow.server:app --host 127.0.0.1 --port "${PORT}" "$@"
