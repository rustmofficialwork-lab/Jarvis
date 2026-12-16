@echo off
title Jarvis AI Assistant - Setup
cd /d "%~dp0"
echo === Setting up Jarvis Offline AI Assistant ===

python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python 3.10+ install nahi hai. Pehle Python install karein.
    pause
    exit /b 1
)

if not exist "venv" (
    echo [1/3] Creating virtual environment...
    python -m venv venv
)

echo [2/3] Installing required packages...
call venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements.txt

echo [3/3] Checking Ollama local model (qwen2.5:1.5b)...
ollama --version >nul 2>&1
if not errorlevel 1 (
    ollama pull qwen2.5:1.5b
) else (
    echo [WARN] Ollama install nahi mila. https://ollama.com se install karein.
)

echo Setup complete! Starting Jarvis...
start "" "venv\Scripts\pythonw.exe" "main.py"
exit /b 0