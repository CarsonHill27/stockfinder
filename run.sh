#!/usr/bin/env bash
# StockFinder launcher — sets up a venv on first run, then starts the dashboard.
set -e
cd "$(dirname "$0")"

if [ ! -d ".venv" ]; then
  echo "First run: creating virtual environment and installing dependencies…"
  python3 -m venv .venv
  ./.venv/bin/pip install --upgrade pip >/dev/null
  ./.venv/bin/pip install -r requirements.txt
fi

if [ ! -f "config.yaml" ]; then
  cp config.example.yaml config.yaml
  echo "Created config.yaml from the example — edit it to tune subreddits/weights."
fi

echo "Starting StockFinder dashboard at http://127.0.0.1:8000 …"
exec ./.venv/bin/python -m stockfinder.cli serve "$@"
