#!/usr/bin/env bash
# CecioClaw Web Station Runner (Linux / macOS)
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR/../../.."

# Activate virtual environment if present
if [ -d "venv" ] && [ -f "venv/bin/activate" ]; then
    source venv/bin/activate
elif [ -d ".venv" ] && [ -f ".venv/bin/activate" ]; then
    source .venv/bin/activate
fi

echo "========================================================"
echo "        CECIOCLAW WEB STATION & INFERENCE MONITOR"
echo "========================================================"
echo "Dashboard online at: http://127.0.0.1:8055"
echo "========================================================"

if command -v python3 >/dev/null 2>&1; then
    exec python3 -m core.channels.web.web_channel "$@"
else
    exec python -m core.channels.web.web_channel "$@"
fi
