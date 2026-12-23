@echo off
setlocal
title JARVIS Unified Advanced
cd /d "%~dp0"

where java >nul 2>&1
if errorlevel 1 goto :install_java

:check_version
for /f "tokens=3" %%V in ('java -version 2^>^&1 ^| findstr /i "version"') do set "JAVA_VERSION=%%~V"
echo %JAVA_VERSION% | findstr /b "21" >nul
if errorlevel 1 (
  echo JARVIS Unified Advanced requires Java 21. Detected: %JAVA_VERSION%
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
for /f "delims=" %%J in ('powershell -NoProfile -Command "$roots=@(Join-Path $env:LOCALAPPDATA 'Programs\Microsoft', $env:ProgramFiles); foreach($r in $roots){ if(Test-Path $r){ $d=Get-ChildItem $r -Directory -Filter 'jdk-21*' -ErrorAction SilentlyContinue | Sort-Object Name -Descending | Select-Object -First 1; if($d){ $p=Join-Path $d.FullName 'bin\java.exe'; if(Test-Path $p){ $p; break } } } }"') do set "JAVA_EXE=%%J"
if not defined JAVA_EXE (
  echo Java 21 was installed but could not be located. Reopen this window and retry.
  pause
  exit /b 1
)
for %%J in ("%JAVA_EXE%") do set "JAVA_HOME=%%~dpJ"
set "PATH=%JAVA_HOME%;%PATH%"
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
  echo JARVIS Unified Advanced build failed. See the error above.
  powershell.exe -NoProfile -Command "try { Add-Type -AssemblyName System.Speech; (New-Object System.Speech.Synthesis.SpeechSynthesizer).Speak('JARVIS unified advanced setup failed. Please review the error shown on screen.') } catch {}"
  pause
  exit /b 1
)
java -jar "%~dp0advanced\build\JARVIS-Unified-Advanced.jar" %*
exit /b %errorlevel%
