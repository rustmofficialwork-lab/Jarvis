param([string]$Message = "Bug fixes and improvements")
$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $repoRoot

# Use the same Python 3.11 environment as the supported launcher.
$pyExe = Join-Path $repoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $pyExe)) {
    $pyExe = Join-Path $repoRoot "venv\Scripts\python.exe" # legacy developer checkout
}
if (-not (Test-Path $pyExe)) {
    throw "Python environment not found. Run Start_Jarvis.bat first."
}

# Verify Python syntax before publishing.
& $pyExe -m py_compile main.py brain.py local_llm.py agent_engine.py ensure_models.py updater.py toggle_jarvis.pyw desktop_automation_adapter.py
if ($LASTEXITCODE -ne 0) { throw "Python syntax validation failed." }

# Auto-increment patch version.
$cfg = Get-Content "version.json" -Raw | ConvertFrom-Json
$parts = $cfg.version.Split(".")
$parts[2] = [string]([int]$parts[2] + 1)
$newVer = $parts -join "."
$cfg.version = $newVer
[System.IO.File]::WriteAllText((Join-Path $repoRoot "version.json"), ($cfg | ConvertTo-Json -Depth 4), [System.Text.UTF8Encoding]::new($false))

# Stage the single supported launcher and runtime files.
$publicFiles = @(
    ".gitignore", "README.md", "version.json", "requirements.txt",
    "Start_Jarvis.bat", "ensure_models.py", "local_llm.py", "agent_engine.py",
    "desktop_automation_adapter.py", "release.ps1", "main.py", "brain.py", "toggle_jarvis.pyw",
    "toggle_jarvis.vbs", "updater.py", "voice_cues"
) | Where-Object { Test-Path $_ }
git add $publicFiles
git commit -m "Release v$newVer - $Message"
if ($LASTEXITCODE -ne 0) { throw "Git commit failed." }
git push
if ($LASTEXITCODE -ne 0) { throw "Git push failed." }
Write-Host "`nPublished v$newVer to GitHub!" -ForegroundColor Cyan
