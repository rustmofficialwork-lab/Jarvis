# Build a small launcher. Python and JARVIS dependencies are installed on first run.
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
$repoRoot = (Get-Location).Path

python -c "import sys; assert sys.version_info >= (3, 10), 'Python 3.10+ required'"
python -m PyInstaller --version | Out-Host

if (Test-Path "build\JARVIS-Launcher") { Remove-Item "build\JARVIS-Launcher" -Recurse -Force }
if (Test-Path "dist\JARVIS-Launcher.exe") { Remove-Item "dist\JARVIS-Launcher.exe" -Force }
if (Test-Path "dist\JARVIS-App") { Remove-Item "dist\JARVIS-App" -Recurse -Force }

$iconArgs = @()
$iconPath = Join-Path $repoRoot "assets\jarvis.ico"
if (Test-Path $iconPath) {
  $iconArgs = @("--icon", $iconPath)
}
python -m PyInstaller --noconfirm --clean --onefile --noconsole @iconArgs --hidden-import=tkinter --hidden-import=_tkinter --hidden-import=PIL --hidden-import=PIL.Image --hidden-import=PIL.ImageDraw --hidden-import=PIL.ImageFilter --hidden-import=PIL.ImageTk --name JARVIS-Launcher --distpath dist --workpath build\pyinstaller-launcher --specpath build bootstrap_launcher.py
if ($LASTEXITCODE -ne 0) { throw "JARVIS launcher build failed with exit code $LASTEXITCODE" }
if (!(Test-Path "dist\JARVIS-Launcher.exe")) { throw "Expected dist\JARVIS-Launcher.exe was not created" }

# Ship application source and data, not Python packages or the Python runtime.
$appStage = Join-Path $repoRoot "dist\JARVIS-App"
New-Item -ItemType Directory -Path $appStage -Force | Out-Null
Get-ChildItem -Path $repoRoot -File -Filter "*.py" | Copy-Item -Destination $appStage
foreach ($file in @("requirements.txt", "requirements-optional.txt", "version.json", ".env.example")) {
  $source = Join-Path $repoRoot $file
  if (Test-Path $source -PathType Leaf) { Copy-Item $source -Destination $appStage }
}
$resourceDirs = @("core", "skills", "knowledge", "assets", "ui", "models", "voice_cues")
foreach ($dir in $resourceDirs) {
  $source = Join-Path $repoRoot $dir
  if (Test-Path $source -PathType Container) {
    Copy-Item $source -Destination $appStage -Recurse
  }
}
# Ship only the tracked MCP example config; never package test-generated runtime data.
$dataStage = Join-Path $appStage "data"
New-Item -ItemType Directory -Path $dataStage -Force | Out-Null
$dataExample = Join-Path $repoRoot "data\mcp_servers.example.json"
if (Test-Path $dataExample -PathType Leaf) {
  Copy-Item $dataExample -Destination $dataStage
}
# Exclude Python bytecode caches created by CI/test runs.
Get-ChildItem -Path $appStage -Directory -Recurse -Filter "__pycache__" |
  Remove-Item -Recurse -Force
Get-ChildItem -Path $appStage -File -Recurse -Filter "*.pyc" |
  Remove-Item -Force
Copy-Item "dist\JARVIS-Launcher.exe" -Destination (Join-Path $appStage "JARVIS.exe")
Write-Host "JARVIS lightweight launcher ready: $((Resolve-Path 'dist\JARVIS-Launcher.exe').Path)"
Write-Host "Application source staged: $((Resolve-Path $appStage).Path)"
