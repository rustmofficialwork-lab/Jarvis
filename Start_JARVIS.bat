@echo off
setlocal enabledelayedexpansion
title JARVIS v4 - Self-Healing Multi-Agent Voice Assistant
cd /d "%~dp0"

echo ========================================================
echo   JARVIS v4 - Self-Healing Multi-Agent Voice Assistant
echo ========================================================

set "PY_CMD="
where py >nul 2>&1
if %errorlevel%==0 (
    py -3 -c "import sys; assert sys.version_info >= (3, 10)" >nul 2>&1
    if !errorlevel!==0 set "PY_CMD=py -3"
)

if "%PY_CMD%"=="" (
    where python >nul 2>&1
    if !errorlevel!==0 (
        python -c "import sys; assert sys.version_info >= (3, 10)" >nul 2>&1
        if !errorlevel!==0 set "PY_CMD=python"
    )
)

if "%PY_CMD%"=="" (
    echo [ERROR] Python 3.10+ is required. Install Python from python.org and re-run Start_JARVIS.bat.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo [SETUP] Creating .venv...
    %PY_CMD% -m venv .venv
)

if exist ".venv\Scripts\python.exe" (
    set RUN_PY=".venv\Scripts\python.exe"
) else (
    set RUN_PY=%PY_CMD%
)

%RUN_PY% bootstrap.py
%RUN_PY% -m core.supervisor %*
pause
