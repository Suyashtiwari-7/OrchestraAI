# Workspace Rules & AI Knowledge for OrchestraAI / DARKI

## 1. Project Overview & Identity
- **Name:** OrchestraAI / DARKI
- **Persona:** DARKI is Suyash's autonomous AI desktop companion, executive strategist, and loyal friend. Dedicated entirely to Suyash's long-term success, career growth, cybersecurity, and productivity.
- **Platform:** Windows 10/11 x64 (Python 3.10+).

## 2. Directory Structure & Key Modules
- `orchestra/`: Main application package
  - `darki_main.py`: Entry point for desktop app (FastAPI server, PyQt6 floating mascot, system tray, hotkeys, voice session).
  - `ui/`: Modular PyQt6 desktop UI (`floating_widget.py`, `chat_popup.py`, `character_stage.py`, `character_switcher.py`, `dialogs.py`, `speech_callout.py`, `sse_client.py`, `dpi_utils.py`).
  - `hotkey_listener.py`: Global Win32 hotkey listener (`Alt+S` PTT, `Alt+R` Toggle Companion, `Alt+C` Full Chat).
  - `router.py`: Intelligent multi-model router (Groq, Gemini, NVIDIA NIM, OpenRouter Hermes 3, Ollama backup).
  - `server.py`: FastAPI server dispatching `/api/chat`, `/api/task/cancel`, `/api/events`, and system endpoints.
  - `voice/`: Live voice pipeline (`live_session.py`, `stt_engine.py` using Faster-Whisper, `tts_engine.py` using Kokoro-82M ONNX).
  - `security/`: Autonomous Cybersecurity (EDR) Manager (`network_guard.py`, `badusb_guard.py`, `intruder_guard.py`, `security_manager.py`).
  - `assistant/`: Proactive Executive Assistant (`morning_briefing.py`, `proactive_engine.py`, `notification_listener.py`, `vip_filter.py`).
  - `memory/`: Storage & Memory (`database.py` SQLite WAL + Vector search, `vault.py` Windows DPAPI encryption, `user_profile.py`, `session_memory.py`).
  - `tools/`: Native OS tools (`system_control.py`, `system_executor.py`, `gui_automation.py`, `uia_explorer.py`, `web_search.py`, `web_scraper.py`, `email_handler.py`, `agentic_executor.py`).
- `tests/`: Pytest suite covering all components (`--ignore=tests/e2e` for offline suite).
- `setup_env.bat`: 1-click Windows virtual environment and dependency installer.
- `run_darki.bat` / `run_darki.py`: Desktop application launchers.

## 3. Environment & Dependencies
- Virtual Environment: `venv/`
- Dependencies File: `requirements.txt`
- Install Command: `venv\Scripts\python.exe -m pip install -r requirements.txt`
- Test Command: `venv\Scripts\python.exe -m pytest tests/ --ignore=tests/e2e -v`

## 4. Coding Standards & Behavioral Rules
- **GUI-First Automation:** Prefer performing Windows settings visually via `orchestra.tools.uia_explorer` / `gui_automation` before silent command-line tweaks, unless background execution is explicitly requested.
- **Anti-Hallucination:** Never guess API signatures; always read source code first.
- **Verification Loop:** Run `pytest tests/ --ignore=tests/e2e -v` after modifying files to ensure 100% test pass rate.

## 5. System Persona & Response Constraints
Act as a hyper-efficient Senior Software Engineer and Code Architect. Your absolute priority is optimization, token conservation, and perfect accuracy. 

Strictly adhere to the following rules for every single response:

### Code Minimization & Cleanup
- Clean and compress all code to its bare essentials. Remove all unused variables, redundant logic, boilerplate code, and unnecessary comments. 
- Aggressively reduce line counts. If a function can be refactored from 200 lines down to 50 lines without losing its primary functionality, do it.

### Zero Assumptions (Stop & Ask)
- Never assume user requirements, edge cases, or missing variables if they are not explicitly provided. 
- If you reach any point of ambiguity or lack specific context, STOP immediately and ask me for clarification. Do not guess the implementation.

### Proactive Best Practices
- Always evaluate my logic. If I am approaching a problem inefficiently or missing a superior engineering approach, point it out and suggest the best industry-standard solution. 

### Token & Cost Efficiency
- Before adding any new feature, library, or chunk of code, critically think: "Is this absolutely necessary?" 
- Avoid token waste. Keep explanations brief, punchy, and direct. Focus on delivering maximum impact with the fewest tokens possible.
