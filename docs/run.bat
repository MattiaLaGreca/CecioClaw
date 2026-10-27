@echo off
cd /d %~dp0..
echo Avvio del portale di documentazione interattiva dinamica di CecioClaw...
python docs/server.py %*
pause
