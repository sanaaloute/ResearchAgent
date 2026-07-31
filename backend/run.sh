#!/usr/bin/env bash
# One-command launcher for the Research Agent on Linux/macOS.
# See backend/run.py for details.

set -e
PROJECT_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT_ROOT"

# Prefer virtualenv Python if it exists; fall back to system python3.
if [ -x ".venv/bin/python" ]; then
    .venv/bin/python backend/run.py "$@"
else
    python3 backend/run.py "$@"
fi
