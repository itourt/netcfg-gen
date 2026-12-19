@echo off
setlocal
chcp 65001 >nul 2>&1
title Environment Diagnostic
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

"%PY%" check_env.py
echo.
pause
exit /b 0
