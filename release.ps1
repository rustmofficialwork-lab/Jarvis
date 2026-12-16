param([string]$Message = "Bug fixes and improvements")
$ErrorActionPreference = "Stop"
Set-Location "D:\GemmaAssistant"
$pyExe = "D:\GemmaAssistant\venv\Scripts\python.exe"

# Verify Python syntax before publishing to public users
& $pyExe -m py_compile main.py brain.py updater.py

# Auto-increment patch version in version.json (e.g. 1.0.0 -> 1.0.1)
$cfg = Get-Content "version.json" -Raw | ConvertFrom-Json
$parts = $cfg.version.Split(".")
$parts[2] = [string]([int]$parts[2] + 1)
$newVer = $parts -join "."
$cfg.version = $newVer
[System.IO.File]::WriteAllText("D:\GemmaAssistant\version.json", ($cfg | ConvertTo-Json -Depth 4), [System.Text.UTF8Encoding]::new($false))

# Stage public files & push to GitHub
$publicFiles = @(".gitignore", "README.md", "version.json", "requirements.txt", "setup.bat", "release.ps1", "main.py", "brain.py", "toggle_jarvis.pyw", "toggle_jarvis.vbs", "updater.py", "voice_cues") | Where-Object { Test-Path $_ }
git add $publicFiles
git commit -m "Release v$newVer - $Message"
git push
Write-Host "`nPublished v$newVer to GitHub!" -ForegroundColor Cyan
