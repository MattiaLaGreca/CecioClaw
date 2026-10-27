#!/usr/bin/env bash
# CecioClaw Test Suite Runner (Linux / macOS)
set -e

cd "$(dirname "$0")/.."

echo "=============================================="
echo "  CecioClaw Test Suite Runner (POSIX)"
echo "=============================================="

if command -v pytest >/dev/null 2>&1; then
    pytest "$@"
elif command -v python3 >/dev/null 2>&1; then
    python3 -m pytest "$@"
else
    python -m pytest "$@"
fi

echo ""
echo "[SUCCESS] All tests passed cleanly!"
