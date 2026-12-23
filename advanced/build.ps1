$ErrorActionPreference = "Stop"
$src = Join-Path $PSScriptRoot "JarvisBrain.java"
$unifiedSrc = Join-Path $PSScriptRoot "JarvisUnifiedBrain.java"
$out = Join-Path $PSScriptRoot "build"
$classes = Join-Path $out "classes"
$unifiedClasses = Join-Path $out "unified-classes"
$jar = Join-Path $out "JARVIS-Advanced.jar"
$unifiedJar = Join-Path $out "JARVIS-Unified-Advanced.jar"

if (-not (Get-Command javac -ErrorAction SilentlyContinue)) {
    throw "JDK 21 is required. Install Microsoft OpenJDK 21, then run this script again."
}
$versionText = (& javac -version 2>&1 | Out-String)
if ($versionText -notmatch '21\.') {
    throw "JDK 21 is required. Detected: $versionText"
}
New-Item -ItemType Directory -Force -Path $classes, $unifiedClasses | Out-Null
Get-ChildItem $classes -Force -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
Get-ChildItem $unifiedClasses -Force -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force

& javac --release 21 -encoding UTF-8 -d $classes $src
if ($LASTEXITCODE -ne 0) { throw "JARVIS Advanced Java compilation failed." }
& javac --release 21 -encoding UTF-8 -d $unifiedClasses $unifiedSrc
if ($LASTEXITCODE -ne 0) { throw "JARVIS Unified Advanced Java compilation failed." }

if (Test-Path $jar) { Remove-Item $jar -Force }
if (Test-Path $unifiedJar) { Remove-Item $unifiedJar -Force }
& jar --create --file $jar --main-class JarvisBrain -C $classes .
if ($LASTEXITCODE -ne 0) { throw "Could not package JARVIS-Advanced.jar." }
& jar --create --file $unifiedJar --main-class JarvisUnifiedBrain -C $unifiedClasses .
if ($LASTEXITCODE -ne 0) { throw "Could not package JARVIS-Unified-Advanced.jar." }
Write-Host "Built $jar"
Write-Host "Built $unifiedJar"
