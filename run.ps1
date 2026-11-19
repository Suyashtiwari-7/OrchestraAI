Write-Host "[DARKI] Terminating any stale background instances..." -ForegroundColor Cyan
Stop-Process -Name python, pythonw -Force -ErrorAction SilentlyContinue

Write-Host "[DARKI] Launching fresh DARKI HUD & Desktop Companion..." -ForegroundColor Green
$projectRoot = Join-Path $PSScriptRoot "OrchestraAI-main"
Set-Location $projectRoot
& ".\venv\Scripts\python.exe" run_darki.py
