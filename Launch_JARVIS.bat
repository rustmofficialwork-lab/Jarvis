@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" main.py --gui
    exit /b 0
)
where pythonw >nul 2>&1
if %errorlevel%==0 (
    start "" pythonw main.py --gui
    exit /b 0
)
where pyw >nul 2>&1
if %errorlevel%==0 (
    start "" pyw -3 main.py --gui
    exit /b 0
)
call "%~dp0Start_JARVIS.bat" --gui
