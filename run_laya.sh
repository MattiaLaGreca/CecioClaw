#!/usr/bin/env bash
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo "========================================================"
echo "  🎯 CecioClaw — Laya (Reflex Layer) Standalone Tester"
echo "========================================================"

if [ -z "$1" ]; then
    echo "Avvio modalità interattiva REPL..."
    echo "(Digita qualsiasi richiesta per visualizzare i punteggi dei tool)"
    echo "(Comandi speciali: :agent RiccBot | :agent TalpaBot | exit)"
    echo ""
    python demo_laya.py --interactive
else
    python demo_laya.py "$@"
fi
