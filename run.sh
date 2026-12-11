#!/usr/bin/env bash
# Start the Emergency module on http://localhost:8003 (macOS / Linux)
set -e
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  python3 -m venv .venv
  ./.venv/bin/pip install -q -r requirements.txt
fi
[ -f .env ] || cp .env.example .env
exec ./.venv/bin/uvicorn app.main:app --reload --port 8003
