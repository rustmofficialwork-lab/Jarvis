@echo off
title Jarvis AI Assistant (Standalone)
cd /d "%~dp0"
if exist "venv\Scripts\pythonw.exe" (
    start "" "venv\Scripts\pythonw.exe" "main.py"
    exit /b 0
)
python --version >nul 2>&1 || winget install -e --id Python.Python.3.11 --silent --accept-package-agreements --accept-source-agreements
python -m venv venv
call venv\Scripts\activate.bat
pip install llama-cpp-python==0.2.90 --prefer-binary --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu
pip install -r requirements.txt
python ensure_models.py
start "" "venv\Scripts\pythonw.exe" "main.py"
exit /b 0
