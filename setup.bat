@echo off
setlocal
title Jarvis AI Assistant
cd /d "%~dp0"

rem Keep one supported setup path and one Python environment.
call "%~dp0Start_Jarvis.bat"
exit /b %errorlevel%
