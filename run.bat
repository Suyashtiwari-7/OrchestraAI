@echo off
cd /d "%~dp0"
if exist "OrchestraAI-main\run_darki.py" cd OrchestraAI-main
if exist "venv\Scripts\python.exe" (
    .\venv\Scripts\python.exe run_darki.py
) else (
    python run_darki.py
)
pause
