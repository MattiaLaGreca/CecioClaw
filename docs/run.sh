#!/bin/bash
cd "$(dirname "$0")/.."
echo "Avvio del portale di documentazione interattiva dinamica di CecioClaw..."
python3 docs/server.py "$@"
