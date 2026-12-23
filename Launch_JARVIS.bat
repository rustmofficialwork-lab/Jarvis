@echo off
setlocal
title JARVIS Setup
cd /d "%~dp0"

rem JARVIS currently requires Python 3.11 for its pinned llama.cpp build.
py -3.11 --version >nul 2>&1
if not errorlevel 1 goto :start

where winget >nul 2>&1
if errorlevel 1 goto :python_help

echo Python 3.11 was not found. Installing it for the current Windows user...
winget install --id Python.Python.3.11 --exact --scope user --silent --accept-package-agreements --accept-source-agreements
if errorlevel 1 goto :python_help

set "PATH=%LOCALAPPDATA%\Programs\Python\Launcher;%LOCALAPPDATA%\Programs\Python\Python311;%PATH%"
py -3.11 --version >nul 2>&1
if errorlevel 1 goto :python_help

:start
call "%~dp0Start_Jarvis.bat"
exit /b %errorlevel%

:python_help
echo.
echo JARVIS needs 64-bit Python 3.11. Automatic installation was unavailable.
echo Install Python 3.11 from the official Python website, then launch JARVIS again:
echo https://www.python.org/downloads/release/python-3119/
echo.
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "try { Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; $s.Speak('JARVIS setup could not continue. Python 3 point 11 is missing or automatic installation failed. Please install Python 3 point 11 and start JARVIS again.'); $s.Dispose() } catch {}"
pause
exit /b 1
