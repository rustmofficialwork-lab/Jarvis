@echo off
setlocal
title Jarvis AI Assistant
cd /d "%~dp0"

rem Use a dedicated Python 3.11 environment for the pinned llama.cpp build.
set "PY=.venv\Scripts\python.exe"
set "PYW=.venv\Scripts\pythonw.exe"

if not exist "%PY%" (
    py -3.11 --version >nul 2>&1
    if errorlevel 1 (
        echo Python 3.11 is required for this build.
        echo Install Python 3.11, reopen this terminal, then run Start_Jarvis.bat again.
        call :speak "JARVIS setup failed because Python 3 point 11 is not installed. Please install it and try again."
        pause
        exit /b 1
    )
    py -3.11 -m venv .venv
    if errorlevel 1 goto :failed
)

"%PY%" -c "import sys; raise SystemExit(0 if sys.version_info[:2] == (3,11) else 1)" >nul 2>&1
if errorlevel 1 (
    echo The .venv folder is not using Python 3.11.
    echo Rename or remove .venv, then run this file again.
    call :speak "JARVIS setup failed because its Python environment is not using Python 3 point 11. Please repair the environment and try again."
    pause
    exit /b 1
)

"%PY%" -c "import PyQt6, sounddevice, faster_whisper, llama_cpp, kokoro_onnx, openwakeword, requests, langgraph" >nul 2>&1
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
start "" "%PYW%" "main.py"
exit /b 0

:failed
echo.
echo JARVIS setup failed. Check the error above, then run Start_Jarvis.bat again.
call :speak "JARVIS setup could not finish. A required dependency or AI model could not be installed or downloaded. Please check the error message on the screen, check your internet connection, and try again."
pause
exit /b 1

:speak
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "try { Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; $s.Speak('%~1'); $s.Dispose() } catch {}"
exit /b 0
