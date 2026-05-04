@echo off
cd /d "C:\Users\matti\Desktop\CecioClaw"
call python -m pytest test/ --tb=short -v
pause