<p align="center">
  <img src="orchestra/static/logo.png" width="120" height="120" alt="DARKI Logo" style="border-radius: 24px;" />
</p>

# DARKI / OrchestraAI 🤖🪄

**Autonomous AI Desktop Companion, Executive Strategist & DevSecOps Guardian**

DARKI is a 100% local-first, privacy-preserving desktop AI companion running natively on Windows 10/11. It combines multi-LLM cognitive routing (NVIDIA NIM & Groq), an autonomous cybersecurity EDR engine, a proactive executive assistant, real-time bidirectional voice (Faster-Whisper + Kokoro-82M ONNX), a glassmorphic floating robot mascot, and Windows DPAPI encrypted memory.

---

## ⚡ 1-Click Setup & Launch

### 1. Automated Setup
Simply extract the repository folder and double-click:
👉 **`setup_env.bat`**

*What this does automatically:*
- Creates the local virtual environment (`venv/`)
- Installs all dependencies from `requirements.txt`
- Sets up `.env` from `.env.example`
- Creates a **`DARKI AI`** shortcut directly on your Windows Desktop

---

### 2. Configure Your API Keys (`.env`)
Open `.env` in Notepad and insert your free API keys:

```ini
# Primary High-Intelligence LLMs (Llama 3.3 70B & DeepSeek R1)
NVIDIA_NIM_API_KEY=your_nvidia_nim_key_here

# Fast Inference & Urgency Scoring (<150ms)
GROQ_API_KEY=your_groq_key_here

# Image Generation (Imagen 3)
GEMINI_API_KEY=your_gemini_key_here
```

* **NVIDIA NIM (Free credits):** [build.nvidia.com](https://build.nvidia.com/)
* **Groq (Free fast API):** [console.groq.com/keys](https://console.groq.com/keys)
* **Google Gemini (Free tier):** [aistudio.google.com/apikey](https://aistudio.google.com/apikey)

---

## 🚀 How to Run DARKI

You have 3 easy ways to launch:
1. **Desktop Shortcut:** Double-click **`DARKI AI`** on your Windows Desktop.
2. **Batch Script:** Double-click [`run_darki.bat`](file:///c:/Users/suyas/Documents/CODE/OrchestraAI-main/OrchestraAI-main/run_darki.bat).
3. **Command Line:**
   ```powershell
   venv\Scripts\python.exe run_darki.py
   ```

---

## ⌨️ Activation & Hotkeys

* 🎙️ **Voice Wake-Up:** Say *"Hey DARKI"* or *"DARKI"* out loud for hands-free control.
* 🗣️ **Hold Push-to-Talk (`Alt + S`):** Hold `Alt + S` from any window, speak your request, and release to get both spoken & on-screen answers.
* 🤖 **Summon Companion (`Alt + R`):** Press `Alt + R` anywhere to show or hide the floating companion on your current screen.
* 💬 **Full Chat (`Alt + C`):** Press `Alt + C` to open the full dashboard window (or bring it to the front if already open).
* 🖱️ **Desktop Mascot:** Click the floating companion to open quick chat & settings.
* 🛑 **Emergency Kill-Switch:** Click the **`🛑`** button in the chat popup or call `/api/task/cancel` to instantly abort active automation steps.
* 🖱️ **Human Mouse Override:** Moving your mouse automatically pauses DARKI's clicks and yields control to you, resuming after 4.5s of idle.

---

## 🏗️ Architectural Overview

`orchestra/` separates cognitive routing (`classifier.py`, `router.py`, `providers/`), modular PyQt6 desktop companions (`ui/`), FastAPI + web UI (`server.py`, `static/`), security (`security/`), voice (`voice/`), memory (`memory/`), and OS automation tools (`tools/`).

```
                                      🤖 DARKI
                                         │
 ┌───────────────────────┬───────────────┴───────────────┬───────────────────────┐
 ▼                       ▼                               ▼                       ▼
🧠 Multi-Model Router    🛡️ EDR Security Engine          🎙️ Voice Pipeline       🗄️ Storage & Memory
 ├─ Groq / NVIDIA NIM     ├─ ARP Anti-Poisoning / MITM    ├─ Faster-Whisper (STT) ├─ SQLite WAL DB
 ├─ Gemini & OpenRouter   ├─ BadUSB Keystroke Defense     ├─ Kokoro-82M ONNX(TTS) ├─ Semantic Vector Search
 └─ Local Ollama (Backup) └─ Intruder Remote Session Kill └─ Silero VAD Wake Word └─ Windows DPAPI Vault
```

---

## 🧪 Testing & Verification

Run the full automated test suite anytime to verify all modules:
```powershell
venv\Scripts\python.exe -m pytest tests/ --ignore=tests/e2e -v
```

