@echo off
setlocal
title Jarvis AI Assistant
cd /d "%~dp0"

set "PY=venv\Scripts\python.exe"
if not exist "%PY%" (
    where python >nul 2>&1
    if errorlevel 1 (
        echo Python 3.11 is required. Installing with winget...
        winget install -e --id Python.Python.3.11 --silent --accept-package-agreements --accept-source-agreements
        if errorlevel 1 (
            echo Python installation failed. Install Python 3.11 and run this file again.
            pause
            exit /b 1
        )
    )
    python -m venv venv
    if errorlevel 1 (
        echo Could not create the virtual environment.
        pause
        exit /b 1
    )
)

if not exist "%PY%" (
    echo Virtual environment Python was not created.
    pause
    exit /b 1
)

"%PY%" -c "import PyQt6, sounddevice, faster_whisper, llama_cpp, kokoro_onnx, openwakeword" >nul 2>&1
if errorlevel 1 (
    echo Installing JARVIS dependencies. This may take several minutes...
    "%PY%" -m pip install --upgrade pip
    if errorlevel 1 goto :failed
    "%PY%" -m pip install llama-cpp-python==0.2.90 --prefer-binary --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu
    if errorlevel 1 goto :failed
    "%PY%" -m pip install -r requirements.txt
    if errorlevel 1 goto :failed
)

echo Checking and preparing AI models...
"%PY%" ensure_models.py
if errorlevel 1 goto :failed

echo Starting JARVIS...
start "" "venv\Scripts\pythonw.exe" "main.py"
exit /b 0

:failed
echo.
echo JARVIS setup failed. Check the error above, then run Start_Jarvis.bat again.
pause
exit /b 1
