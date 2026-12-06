@echo off
title CecioClaw Web Station
cd /d "%~dp0..\..\.."
echo ========================================================
echo         CECIOCLAW WEB STATION ^& INFERENCE MONITOR
echo ========================================================
echo Dashboard online at: http://127.0.0.1:8055
echo ========================================================
python -m core.channels.web.web_channel %*
pause
