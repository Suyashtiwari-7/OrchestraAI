@echo off
echo [DARKI] Terminating any stale background instances...
taskkill /F /IM python.exe /IM pythonw.exe 2>nul
echo [DARKI] Launching fresh DARKI HUD & Desktop Companion...
cd /d "%~dp0OrchestraAI-main"
.\venv\Scripts\python.exe run_darki.py
pause
