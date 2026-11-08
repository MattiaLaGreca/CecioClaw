@echo off
cd /d %~dp0..
echo ==============================================
echo   CecioClaw Test Suite Runner (Windows)
echo ==============================================
pytest %*
if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [ERROR] Test suite failed!
    exit /b %ERRORLEVEL%
)
echo.
echo [SUCCESS] All tests passed cleanly!
