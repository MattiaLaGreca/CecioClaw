#!/usr/bin/env bash
echo "========================================================"
echo "       CECIOCLAW + INFERENCE MONITOR (INTEGRATED)"
echo "========================================================"
echo "[1/3] Starting Inference Monitor in background on port 8055..."
python -m uvicorn inference_monitor.app:app --host 127.0.0.1 --port 8055 &
sleep 2
echo "[2/3] Inference Monitor online at http://127.0.0.1:8055"
echo "[3/3] Starting CecioClaw..."
echo "========================================================"
python main.py "$@"
