#!/usr/bin/env bash
# CecioClaw CLI Client Runner (Linux / macOS)
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR/../../.."

# Activate virtual environment if present
if [ -d "venv" ] && [ -f "venv/bin/activate" ]; then
    source venv/bin/activate
elif [ -d ".venv" ] && [ -f ".venv/bin/activate" ]; then
    source .venv/bin/activate
fi

if command -v python3 >/dev/null 2>&1; then
    exec python3 -m core.channels.cli "$@"
else
    exec python -m core.channels.cli "$@"
fi
