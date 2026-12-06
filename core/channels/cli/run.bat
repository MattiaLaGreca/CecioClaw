@echo off
if not defined CECIOCLAW_CLI_MAX (
    set "CECIOCLAW_CLI_MAX=1"
    start "CecioClaw CLI" /MAX cmd /c "%~f0" %*
    exit /b
)
title CecioClaw CLI
cd /d "%~dp0..\..\.."
python -m core.channels.cli %*
pause
