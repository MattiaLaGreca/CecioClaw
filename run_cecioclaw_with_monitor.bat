@echo off
title CecioClaw + Inference Monitor
echo ========================================================
echo        CECIOCLAW + INFERENCE MONITOR (INTEGRATED)
echo ========================================================
echo [1/3] Starting Inference Monitor in background on port 8055...
start "" /B python -m uvicorn inference_monitor.app:app --host 127.0.0.1 --port 8055
timeout /t 2 /nobreak >nul
echo [2/3] Opening Inference Monitor dashboard in browser...
start http://127.0.0.1:8055
echo [3/3] Starting CecioClaw...
echo ========================================================
python main.py %*
pause
