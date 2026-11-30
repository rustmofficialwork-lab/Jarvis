$ErrorActionPreference = "Stop"

$env:OLLAMA_HOST = "127.0.0.1:11435"
$env:OLLAMA_NO_CLOUD = "1"
$modelsDir = Join-Path $env:APPDATA "JARVISDesktop\models"
New-Item -ItemType Directory -Force -Path $modelsDir | Out-Null
$env:OLLAMA_MODELS = $modelsDir

$bundleRoot = Join-Path $PSScriptRoot "offline-ai-bundle"
$ollamaExe = Join-Path $bundleRoot "ollama\ollama.exe"
if (-not (Test-Path -LiteralPath $ollamaExe -PathType Leaf)) {
    $found = Get-ChildItem -Path (Join-Path $bundleRoot "ollama") -Filter "ollama.exe" -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($found) { $ollamaExe = $found.FullName }
}
if (-not (Test-Path -LiteralPath $ollamaExe -PathType Leaf)) {
    throw "JARVIS Ollama runtime is missing from this installer. Re-download the latest setup."
}

Write-Host "JARVIS local AI runtime setup" -ForegroundColor Cyan
Write-Host "Model downloads are optional and are not included in the installer."
Write-Host "Persistent model storage: $modelsDir"

$ready = $false
try {
    Invoke-RestMethod -Uri "http://127.0.0.1:11435/api/tags" -TimeoutSec 2 | Out-Null
    $ready = $true
} catch {
    Start-Process -FilePath $ollamaExe -ArgumentList "serve" -WindowStyle Hidden | Out-Null
}
if (-not $ready) {
    for ($attempt = 0; $attempt -lt 45; $attempt++) {
        Start-Sleep -Seconds 2
        try {
            Invoke-RestMethod -Uri "http://127.0.0.1:11435/api/tags" -TimeoutSec 2 | Out-Null
            $ready = $true
            break
        } catch {}
    }
}
if (-not $ready) {
    throw "Ollama could not start. Restart JARVIS and choose Retry in the Local AI Model Manager."
}

Write-Host "Ollama runtime is ready. No model has been downloaded." -ForegroundColor Green
Write-Host "Open JARVIS and use the Local AI Model Manager to choose and automatically install a model."
