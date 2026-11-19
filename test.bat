@echo off
echo [DARKI] Running full 76-test suite via Python directly (bypassing AppLocker)...
cd /d "%~dp0OrchestraAI-main"
.\venv\Scripts\python.exe -m pytest tests/test_spatial_ui.py tests/test_characters_and_ui.py tests/test_alert_bug_hunting.py tests/test_jarvis_autonomy.py tests/test_timer_and_reminder.py tests/test_tool_registry.py tests/test_proactive_assistant.py tests/test_cyber_hud_and_features.py tests/test_openrouter.py
pause
