@echo off
setlocal
chcp 65001 >nul 2>&1
title Network Configuration Generator
cd /d "%~dp0"

set "PY=C:\Users\ZH\AppData\Local\Programs\Python\Python313\python.exe"

if not exist "%PY%" (
    echo [ERROR] Python not found:
    echo   %PY%
    echo.
    echo Edit this file and set PY correctly.
    pause
    exit /b 1
)

echo ========================================
echo   Network Configuration Generator
echo ========================================
echo.
echo Starting GUI...
echo Keep this window open. Close it to exit.
echo ----------------------------------------
echo.
"%PY%" -m gui.app
set RC=%errorlevel%
echo.
echo ----------------------------------------
if not "%RC%"=="0" (
    echo [ERROR] Exit code: %RC%
    echo Copy the messages above and send back.
    pause
)
exit /b %RC%
