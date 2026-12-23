@echo off
setlocal
title JARVIS Advanced
cd /d "%~dp0"

where java >nul 2>&1
if errorlevel 1 goto :install_java

:check_version
for /f "tokens=3" %%V in ('java -version 2^>^&1 ^| findstr /i "version"') do set "JAVA_VERSION=%%~V"
echo %JAVA_VERSION% | findstr /b "21" >nul
if errorlevel 1 (
  echo JARVIS Advanced requires Java 21. Detected: %JAVA_VERSION%
  goto :install_java
)
goto :build

:install_java
where winget >nul 2>&1
if errorlevel 1 (
  echo Java 21 was not found and winget is unavailable.
  echo Install Microsoft OpenJDK 21, then run this file again.
  pause
  exit /b 1
)
echo Installing Microsoft OpenJDK 21 for the current user...
winget install --id Microsoft.OpenJDK.21 --exact --scope user --silent --accept-package-agreements --accept-source-agreements
if errorlevel 1 (
  echo Automatic Java installation failed. Install Microsoft OpenJDK 21 manually.
  pause
  exit /b 1
)
set "PATH=%LOCALAPPDATA%\Programs\Microsoft\jdk-21.0.\bin;%PATH%"
where java >nul 2>&1
if errorlevel 1 (
  echo Java was installed. Close and reopen this window, then retry.
  pause
  exit /b 1
)
goto :check_version

:build
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0advanced\build.ps1"
if errorlevel 1 (
  echo JARVIS Advanced build failed. See the error above.
  powershell.exe -NoProfile -Command "try { Add-Type -AssemblyName System.Speech; (New-Object System.Speech.Synthesis.SpeechSynthesizer).Speak('JARVIS advanced setup failed. Please review the error shown on screen.') } catch {}"
  pause
  exit /b 1
)
java -jar "%~dp0advanced\build\JARVIS-Advanced.jar" %*
exit /b %errorlevel%
