@echo off
setlocal
cd /d %~dp0..\..\..

echo ========================================================
echo   🎯 CecioClaw — Laya (Reflex Layer) Standalone Tester
echo ========================================================

if "%~1"=="" (
    echo Avvio modalita interattiva REPL...
    echo (Digita qualsiasi richiesta per visualizzare i punteggi dei tool)
    echo (Comandi speciali: :agent RiccBot ^| :agent TalpaBot ^| exit)
    echo.
    python -m core.engine.demo.demo_laya --interactive
) else (
    python -m core.engine.demo.demo_laya %*
)

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [ERROR] L'esecuzione di demo_laya ha riscontrato un errore.
    pause
)
