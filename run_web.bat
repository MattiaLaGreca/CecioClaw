if not "%1" == "max" start /MAX cmd /c "%~f0" max & exit /b
@echo off
cd /d %~dp0
python -m core.channels.web_channel
pause
