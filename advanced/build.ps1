$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$src = Join-Path $PSScriptRoot "JarvisBrain.java"
$out = Join-Path $PSScriptRoot "build"
$classes = Join-Path $out "classes"
$jar = Join-Path $out "JARVIS-Advanced.jar"

if (-not (Get-Command javac -ErrorAction SilentlyContinue)) {
    throw "JDK 21 is required. Install Microsoft OpenJDK 21, then run this script again."
}
$versionText = (& javac -version 2>&1 | Out-String)
if ($versionText -notmatch '21\.') {
    throw "JDK 21 is required. Detected: $versionText"
}
New-Item -ItemType Directory -Force -Path $classes | Out-Null
Get-ChildItem $classes -Force -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
& javac --release 21 -encoding UTF-8 -d $classes $src
if ($LASTEXITCODE -ne 0) { throw "JARVIS Advanced Java compilation failed." }
if (Test-Path $jar) { Remove-Item $jar -Force }
& jar --create --file $jar --main-class JarvisBrain -C $classes .
if ($LASTEXITCODE -ne 0) { throw "Could not package JARVIS-Advanced.jar." }
Write-Host "Built $jar"
