"""
OrchestraAI — FastAPI Server
==============================
Backend server exposing routing, classification, memory, and tool actions
via a clean HTTP API. Serves static files for the responsive Web UI.
"""

import asyncio
import base64
import json
import logging
import os
import queue
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

from .config import (
    ENV_PATH,
    MODELS,
    PROJECT_ROOT,
    ROUTING_TABLE,
    ProviderName,
    TaskType,
    api_keys,
    set_openrouter_model,
    settings,
)
from .classifier import ClassificationResult, TaskClassifier
from .router import ModelRouter
from .memory.session_memory import SessionMemory
from .memory.user_profile import UserProfileMemory
from .memory.extractor import InsightExtractor
from .tools.file_manager import process_response_for_files
from .tools.web_scraper import extract_url, scrape_url, format_scraped_content
from .tools.image_saver import save_image
from .tools.system_executor import execute_system_command
from .tools.web_search import execute_web_search
from .tools.document_reader import gather_referenced_documents
from .tools.codebase_search import execute_codebase_search
from .tools.code_sandbox import execute_python_sandbox
from .characters import character_registry, build_character_system_prompt
from .events import event_bus
from .generative_ui import (
    GENERATIVE_UI_DIRECTIVE,
    GUIDE_WALKTHROUGH_TOOL,
    RENDER_WIDGET_TOOL,
    GenerativeStreamParser,
    extract_ui_outputs_from_response,
    unscrub_value,
)

SYSTEM_COMMAND_PROMPT = """You are a precise OS & desktop system command interpreter for OrchestraAI (JARVIS/DARKI).
Your job is to parse the user's intent (plus any Recent Context follow-up corrections) and output a STRICT JSON command using verified built-in actions.

Action Types and Parameters:
1. "play_media": Play a song, music track, album, or video directly (auto-resolves direct playable YouTube video or Spotify track).
   - "target": clean song/video/artist query (e.g. "shape of you"). Fix obvious user typos cleanly.
   - "platform": "youtube" | "spotify" | "default" | null.
   - "browser": "brave" | "chrome" | "edge" | "default" | null.
   - "mode": "normal" | "incognito" | "private" | "tor" | null.
2. "open_browser": Open a browser window or navigate to a URL with optional privacy/Tor mode.
   - "target": URL (e.g. "https://github.com") OR "" (empty string) to simply open a new browser / Private / Tor window without a URL.
   - "browser": "brave" | "chrome" | "edge" | "default" | null.
   - "mode": "normal" | "incognito" | "private" | "tor" | "guest" | "new_window" | null.
   - "args": optional list of safe CLI flags (e.g. ["--tor"] or ["--incognito"]).
3. "launch_app": Launch a local application (e.g. "notepad", "calc", "brave --tor", "outlook", or a local document path).
   - "target": app name or executable command, "mode": optional browser mode if launching a browser.
4. "open_app_and_type": Open a desktop application (e.g. Notepad, Word, VS Code) AND visibly type text into its window.
   - "target": app name/executable (e.g. "notepad", "winword", "code").
   - "file_content": exact text to type inside the application.
   - "window": optional window title hint.
5. "gui_type": Type text directly into the active window OR a specific open window.
   - "target": text to type.
   - "window": optional partial window title or app name to focus before typing (e.g. "notepad", "brave").
6. "gui_focus": Bring an already-open window to the foreground.
   - "target": partial window title or app name (e.g. "notepad", "youtube", "brave").
7. "gui_hotkey": Press a keyboard shortcut (e.g. "ctrl+s", "ctrl+t", "ctrl+w", "ctrl+shift+n", "alt+f4", "win+d", "alt+tab").
   - "target": hotkey combination separated by "+", optional "window" to focus first.
8. "gui_key": Press a single keyboard key (e.g. "enter", "tab", "escape", "space", "up", "down", "backspace").
   - "target": key name, optional "presses" (int), optional "window" to focus first.
9. "gui_uia_click": Click a named UI button/control inside an open window.
   - "target": partial window title/app name, "file_content": exact UI button/element text to click.
10. "sequence": Run 2 to 6 ordered system actions when a prompt requires multiple steps (e.g. focus window then press hotkey, set volume then play a song).
   - "steps": JSON array of action objects matching this schema.
11. "run_terminal": target (command to execute in cmd). Use ONLY for genuine shell commands (git, dir, pip, etc.), NEVER for GUI typing or guessing flags!
12. "run_python": target (Python script to compute/process data and print output). NEVER use for GUI typing!
13. "draft_email" / "send_email": target (email), email_to, email_subject, email_body.
14. "read_inbox": email_index (count to read, default 5).
15. "reply_email": email_index, email_body.
16. "file_create": target (filepath), file_content (content).
17. "file_move": target (source path), file_dest (destination path).
18. "file_rename": target (file path), file_new_name (new file name).
19. "file_search": target (query term), file_dest (optional root directory path).
20. "file_delete": target (filepath to delete).
21. "file_read": target (filepath to read).
22. "system_volume": level (0-100, or null to query), or target ("up", "down", "mute", "max").
23. "system_brightness": level (0-100, or null to query), or target ("up", "down").
24. "system_lock": lock workstation.
25. "system_screenshot": capture and save a screenshot.
26. "screenshot_vision": capture screenshot and analyze with vision AI; target (optional question).
27. "system_info": get OS, processor, uptime, and battery info.
28. "system_power_mode": target ("saver", "balanced", or "high").
29. "media_key": target ("play_pause" | "pause" | "play" | "next" | "previous" | "skip" | "stop" | "mute"). Global Windows multimedia keys.
30. "screen_glance": inspect foreground window, clipboard, and screen context.
31. "clipboard_get" / "clipboard_set": read clipboard OR copy "target" text to clipboard.
32. "schedule_meeting" / "set_reminder": Outlook/Calendar meeting or Windows reminder.
33. "install_app" / "search_app": search or install desktop apps via winget.
34. "phone_call": target (phone number).

Critical JARVIS Execution Rules (MUST FOLLOW):
1. **Direct Media Playback**: When asked to play a song, music, or video (e.g., "play shape of you", "play shap of you", "play jazz"), ALWAYS choose "play_media" with the clean query in "target". NEVER pass `youtube.com/results?search_query=...` to "open_browser" (unless user explicitly asks to view search results without playing). For pause/resume/next/mute, use "media_key".
2. **Browser Private / Incognito / Tor Windows**:
   - "use brave tor window" / "open brave with tor" -> `{"action": "open_browser", "target": "", "browser": "brave", "mode": "tor"}`.
   - "use private window" / "brave private" / "brave incognito" / "no i mean use the prive window" (in follow-up to Brave) -> `{"action": "open_browser", "target": "", "browser": "brave", "mode": "incognito"}` (or matching browser "chrome"/"edge").
   - Edge InPrivate -> `"browser": "edge", "mode": "private"`. Chrome Incognito -> `"browser": "chrome", "mode": "incognito"`.
   - NEVER open `https://www.torproject.org/` or download pages unless the user literally asks to visit or download from torproject.org!
3. **Typing in Notepad & GUI Apps**:
   - When asked to type/write text into Notepad (or Word/VS Code/any desktop editor), e.g., "type im sexy in notepad", "write im good in notepad":
     ALWAYS use `"open_app_and_type"` with `"target": "notepad"` and `"file_content": "<text to type>"` (or `"gui_type"` with `"window": "notepad"` and `"target": "<text>"` if explicitly referring to an already-open window without opening a new tab).
   - NEVER use `"launch_app"` alone when the user asked to write/type text!
   - NEVER use `"run_python"`, `"run_terminal"`, or fake CLI flags like `notepad.exe -m "..."`!
4. **Never Invent CLI Flags**: Only use documented built-in actions and standard browser mode flags (`--tor`, `--incognito`, `--inprivate`).
5. **Follow-Up Corrections**: Inspect "Recent Context" carefully! If the user corrects your last action (e.g., "no i mean private window", "not python, just write in notepad", "play it in chrome instead"), carry over the active browser/app/intent from Recent Context and execute the corrected action cleanly.

Response Format:
Respond with a SINGLE raw JSON object. No markdown code fences, no extra prose.

JSON Structure:
{
  "action": "<action_type>",
  "target": "<target_value_or_empty_string>",
  "browser": "brave" | "chrome" | "edge" | "default" | null,
  "mode": "normal" | "incognito" | "private" | "tor" | "guest" | "new_window" | null,
  "platform": "youtube" | "spotify" | "default" | null,
  "window": "<optional_window_title_or_null>",
  "file_content": "<text_to_type_or_file_content_or_null>",
  "reasoning": "<Simple, clear human-friendly explanation naming the specific app/browser/action>",
  "email_to": "<recipient_or_null>",
  "email_subject": "<subject_or_null>",
  "email_body": "<body_or_null>",
  "email_index": <int_or_null>,
  "file_dest": "<destination_path_or_null>",
  "file_new_name": "<new_name_or_null>",
  "level": <int_or_null>,
  "steps": <optional_list_of_step_dicts_for_sequence_or_null>
}"""

# Set up logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("orchestra.server")

# Initialize components
classifier = TaskClassifier()
router = ModelRouter()
memory = SessionMemory()
character_registry.attach_db(memory.db)
profile_memory = UserProfileMemory(db=memory.db)
extractor = InsightExtractor(db=memory.db, router=router)
extractor.start_background_timer()  # Batch extraction every 5 minutes during idle



try:
    from .voice.tts_engine import TTSEngine
    _boot_char = character_registry.get_active()
    tts_engine = TTSEngine(
        voice_name=_boot_char.kokoro_voice or "af_heart",
        edge_voice=_boot_char.edge_voice or settings.voice_name or "en-US-GuyNeural",
    )
    _voice_enabled = settings.voice_enabled
    logger.info(f"Speech Engine (TTS) initialized (character={_boot_char.name}, voice={_boot_char.edge_voice}, enabled={settings.voice_enabled}).")
except Exception as e:
    logger.error(f"Speech Engine (TTS) init failed: {e}")
    tts_engine = None
    _voice_enabled = False

# --- Initialize Autonomous Cybersecurity (EDR) Manager ---
try:
    from .security.security_manager import SecurityManager
    security_manager = SecurityManager(
        on_voice_alert=lambda msg: tts_engine.speak_text_async(msg) if tts_engine and _voice_enabled else None
    )
    security_manager.start()
    logger.info("Autonomous Cybersecurity (EDR) Manager started.")
except Exception as e:
    logger.error(f"Security Manager init failed: {e}")
    security_manager = None

# --- Initialize Proactive Executive Assistant Engine ---
try:
    from .assistant.proactive_engine import ProactiveEngine
    proactive_engine = ProactiveEngine(
        router=router,
        db=memory.db,
        on_voice_alert=lambda msg: tts_engine.speak_text_async(msg) if tts_engine and _voice_enabled else None,
        on_notification_alert=lambda payload: event_bus.emit("proactive_alert", payload),
    )
    proactive_engine.start()
    logger.info("Proactive Executive Assistant Engine started.")
except Exception as e:
    logger.error(f"Proactive Engine init failed: {e}")
    proactive_engine = None

# Auto-scan installed apps and sync with user profile facts
try:
    from .tools.system_executor import check_app_installation_status, get_browser_path

    _APP_LABELS = {
        "outlook": "Microsoft Outlook desktop app",
        "todo": "Microsoft To Do desktop app",
        "spotify": "Spotify app",
        "whatsapp": "WhatsApp app",
        "vlc": "VLC Media Player app",
    }
    _app_checks = [
        *((label, lambda k=key: bool(check_app_installation_status(k).get("installed"))) for key, label in _APP_LABELS.items()),
        *((f"{b.capitalize()} browser", lambda br=b: bool(get_browser_path(br))) for b in ("brave", "chrome", "edge")),
    ]
    for display_name, check_fn in _app_checks:
        try:
            fact = f"{display_name} is installed on this machine."
            if check_fn():
                profile_memory.add_fact(fact)
            else:
                profile_memory.remove_fact(fact)
        except Exception:
            pass
except Exception as e:
    logger.error(f"Error scanning installed apps on startup: {e}")

app = FastAPI(
    title="OrchestraAI Server",
    description="Web server API for multi-model AI routing",
    version="1.0.0",
)

# Enable CORS for local network and cross-origin debugging
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# --- Request/Response Models ---

class ChatRequest(BaseModel):
    prompt: str
    provider_override: Optional[str] = None  # e.g. "gemini", "groq", "cerebras"
    image_base64: Optional[str] = None
    character_id: Optional[str] = None
    enable_generative_ui: bool = True
    client_source: Optional[str] = None


class CharacterSelectRequest(BaseModel):
    character_id: str


class CharacterCustomizeRequest(BaseModel):
    name: Optional[str] = None
    tagline: Optional[str] = None
    kokoro_voice: Optional[str] = None
    edge_voice: Optional[str] = None
    verbosity: Optional[str] = None
    accent: Optional[str] = None
    persona_directives: Optional[str] = None

class ExecuteCommandRequest(BaseModel):
    command: str

class ExecuteSandboxRequest(BaseModel):
    code: str

class InstallAppRequest(BaseModel):
    app_name: Optional[str] = None
    app_id: Optional[str] = None

class HistoryItemActionRequest(BaseModel):
    timestamp: str


class EmailDraftRequest(BaseModel):
    to: str
    subject: str
    body: str
    cc: Optional[str] = ""
    bcc: Optional[str] = ""

class EmailSendRequest(BaseModel):
    to: str
    subject: str
    body: str
    cc: Optional[str] = ""
    bcc: Optional[str] = ""
    smtp_server: Optional[str] = None
    smtp_port: Optional[int] = None
    smtp_email: Optional[str] = None
    smtp_password: Optional[str] = None

class EmailReplyRequest(BaseModel):
    index: int
    reply_body: str
    reply_all: Optional[bool] = False

class FileCreateRequest(BaseModel):
    path: str
    content: Optional[str] = ""

class FileDeleteRequest(BaseModel):
    path: str

class VolumeSetRequest(BaseModel):
    level: int

class BrightnessSetRequest(BaseModel):
    level: int

class MeetingScheduleRequest(BaseModel):
    subject: str
    date: str
    time: str
    duration: int = 60
    body: str = ""

class ReminderSetRequest(BaseModel):
    message: str
    date: str
    time: str

class ChatResponse(BaseModel):
    success: bool
    content: str
    task_type: str
    classification_confidence: float
    classification_reasoning: str
    model_used: str
    provider_used: str
    latency_ms: float
    used_fallback: bool
    image_url: Optional[str] = None
    saved_files: List[str] = []
    options: Optional[List[Dict[str, str]]] = []
    api_alert: Optional[str] = None
    pii_masked: bool = False
    pii_count: int = 0
    widgets: List[Dict[str, Any]] = []
    walkthrough: Optional[Dict[str, Any]] = None
    timer: Optional[Dict[str, Any]] = None

class SaveKeysRequest(BaseModel):
    nvidia_nim_api_key: Optional[str] = None
    groq_api_key: Optional[str] = None
    gemini_api_key: Optional[str] = None
    openrouter_api_key: Optional[str] = None
    openrouter_model: Optional[str] = None
    custom_keys: Optional[List[Dict[str, Any]]] = None

# --- API Endpoints ---

def _require_success(res: dict) -> dict:
    if not res.get("success"):
        raise HTTPException(status_code=500, detail=res.get("error"))
    return res

def _sync_tts_voice(char) -> None:
    if tts_engine is None:
        return
    try:
        tts_engine.set_voice(voice_name=char.kokoro_voice, edge_voice=char.edge_voice)
    except Exception as e:
        logger.debug(f"TTS voice update failed during character switch: {e}")

@app.get("/api/keys")
def get_api_keys():
    """Retrieve custom prioritized API keys and legacy statuses for UI configuration."""
    from .api_keys_manager import custom_keys_manager, mask_api_key
    return {
        "custom_keys": custom_keys_manager.get_keys(masked=True),
        "nvidia_nim_configured": bool(api_keys.nvidia_nim),
        "groq_configured": bool(api_keys.groq),
        "gemini_configured": bool(api_keys.gemini),
        "openrouter_configured": bool(api_keys.openrouter),
        "openrouter_model": settings.openrouter_model,
        "nvidia_nim_masked": mask_api_key(api_keys.nvidia_nim),
        "groq_masked": mask_api_key(api_keys.groq),
        "gemini_masked": mask_api_key(api_keys.gemini),
        "openrouter_masked": mask_api_key(api_keys.openrouter),
    }

def _active_env_path() -> Path:
    return ENV_PATH if ENV_PATH.exists() else (PROJECT_ROOT / ".env")


@app.post("/api/keys")
def save_api_keys(req: SaveKeysRequest):
    """Save custom prioritized API keys or individual keys to runtime and .env."""
    from .api_keys_manager import custom_keys_manager
    env_file = _active_env_path()

    updated = []
    if req.custom_keys is not None:
        updated = custom_keys_manager.save_keys(req.custom_keys)
        api_keys.gemini = os.getenv("GEMINI_API_KEY") or None
        api_keys.groq = os.getenv("GROQ_API_KEY") or None
        api_keys.nvidia_nim = os.getenv("NVIDIA_NIM_API_KEY") or None
        api_keys.openrouter = os.getenv("OPENROUTER_API_KEY") or None
    else:
        provider_updates: Dict[str, str] = {}
        env_updates: Dict[str, str] = {}

        for val, attr, prov_name, env_k, label in (
            (req.nvidia_nim_api_key, "nvidia_nim", "nvidia_nim", "NVIDIA_NIM_API_KEY", "NVIDIA NIM"),
            (req.groq_api_key, "groq", "groq", "GROQ_API_KEY", "Groq"),
            (req.gemini_api_key, "gemini", "gemini", "GEMINI_API_KEY", "Gemini"),
            (req.openrouter_api_key, "openrouter", "openrouter", "OPENROUTER_API_KEY", "OpenRouter"),
        ):
            if val is not None and val.strip():
                cleaned = val.strip()
                setattr(api_keys, attr, cleaned)
                os.environ[env_k] = cleaned
                provider_updates[prov_name] = cleaned
                env_updates[env_k] = cleaned
                updated.append(label)

        if req.openrouter_model is not None and req.openrouter_model.strip():
            env_updates["OPENROUTER_MODEL"] = set_openrouter_model(req.openrouter_model)
            updated.append("OpenRouter Model")

        if provider_updates:
            custom_keys_manager.set_provider_keys(provider_updates)
        if env_updates and (not provider_updates or custom_keys_manager.env_path != env_file or "OPENROUTER_MODEL" in env_updates):
            _persist_env_updates(env_updates)

    if req.custom_keys is not None and req.openrouter_model is not None and req.openrouter_model.strip():
        cleaned_model = set_openrouter_model(req.openrouter_model)
        _persist_env_updates({"OPENROUTER_MODEL": cleaned_model})

    for component in (router, classifier):
        try:
            component.reinitialize_providers()
        except Exception:
            pass

    return {
        "status": "success",
        "message": f"Successfully updated {', '.join(updated) if updated else 'keys'} in priority order!",
        "custom_keys": custom_keys_manager.get_keys(masked=True),
        "openrouter_model": settings.openrouter_model,
        "configured": {
            "nvidia_nim": bool(api_keys.nvidia_nim),
            "groq": bool(api_keys.groq),
            "gemini": bool(api_keys.gemini),
            "openrouter": bool(api_keys.openrouter),
        },
    }

@app.get("/api/status")
def get_status():
    """Check API key configurations and provider health."""
    key_status = api_keys.validate()
    display_names = {
        "nvidia_nim": "NVIDIA NIM",
        "groq": "Groq",
        "gemini": "Gemini",
        "openrouter": "OpenRouter",
        "ollama": "Local Ollama",
    }
    providers = [
        {
            "name": provider.value,
            "display_name": display_names.get(provider.value, provider.value.capitalize()),
            "configured": bool(key_status.get(provider, False)),
            "healthy": bool(key_status.get(provider, False)),
        }
        for provider in ProviderName
    ]
    return {
        "app_name": settings.app_name,
        "version": settings.app_version,
        "tagline": settings.app_tagline,
        "providers": providers,
        "local_ip": get_local_ip(),
        "active_character": character_registry.get_active().to_dict(),
    }


def _resolve_user_name() -> str:
    name = getattr(settings, "user_name", None) or "Suyash"
    try:
        for fact in getattr(profile_memory, "_facts", []):
            if str(fact).lower().startswith("my name is "):
                extracted = str(fact)[11:].strip()
                if extracted:
                    return extracted
    except Exception:
        pass
    return name


def _decode_image_base64(raw: Optional[str]) -> Optional[bytes]:
    if not raw or not isinstance(raw, str):
        return None
    payload = raw.strip()
    if not payload:
        return None
    if "," in payload and payload.lower().startswith("data:"):
        payload = payload.split(",", 1)[1].strip()
    try:
        return base64.b64decode(payload, validate=True)
    except Exception:
        try:
            return base64.b64decode(payload)
        except Exception:
            return None


@app.get("/api/character")
def get_characters():
    """Return all available companion characters and the currently active one."""
    return {
        "active": character_registry.get_active().to_dict(),
        "characters": [c.to_dict() for c in character_registry.list_characters()],
    }


@app.post("/api/character")
def select_character(req: CharacterSelectRequest):
    """Switch active companion character across widget, web UI, voice, and LLM persona."""
    try:
        active = character_registry.set_active(req.character_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))

    _sync_tts_voice(active)
    payload = {
        "active": active.to_dict(),
        "characters": [c.to_dict() for c in character_registry.list_characters()],
    }
    event_bus.emit("character_changed", payload)
    return {"success": True, **payload}


@app.post("/api/character/{character_id}/customize")
def customize_character(character_id: str, req: CharacterCustomizeRequest):
    """Customize a character's name, accent color, voice, or response verbosity."""
    updates = req.model_dump(exclude_none=True) if hasattr(req, "model_dump") else req.dict(exclude_none=True)
    try:
        updated = character_registry.update_customization(character_id, updates)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))

    active = character_registry.get_active()
    if active.id == updated.id:
        _sync_tts_voice(active)

    payload = {
        "active": active.to_dict(),
        "updated": updated.to_dict(),
        "characters": [c.to_dict() for c in character_registry.list_characters()],
    }
    event_bus.emit("character_changed", payload)
    return {"success": True, **payload}


@app.get("/api/events")
async def stream_events(request: Request):
    """Server-Sent Events endpoint pushing live updates to Desktop Widget & Web UI."""
    sub_queue = event_bus.subscribe()

    async def event_generator():
        try:
            yield event_bus.format_sse({
                "id": 0,
                "type": "connected",
                "timestamp": time.time(),
                "data": {"active_character": character_registry.get_active().to_dict()},
            })
            while not await request.is_disconnected():
                try:
                    envelope = await asyncio.to_thread(sub_queue.get, True, 15.0)
                    yield event_bus.format_sse(envelope)
                except queue.Empty:
                    yield ": keepalive\n\n"
        finally:
            event_bus.unsubscribe(sub_queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )

@app.get("/api/models")
def get_models():
    """Retrieve model routing table configuration."""
    return {
        "routes": [
            {
                "task_type": task_type.value,
                "description": route.description,
                "primary_model": MODELS[route.primary].display_name,
                "primary_provider": MODELS[route.primary].provider.value,
                "fallback_model": MODELS[route.fallback].display_name,
                "fallback_provider": MODELS[route.fallback].provider.value,
            }
            for task_type, route in ROUTING_TABLE.items()
        ]
    }

@app.get("/api/history")
def get_history(limit: int = 500):
    """Get conversation history for the current session."""
    return {
        "history": [
            {
                "role": entry.role,
                "content": entry.content,
                "model_used": entry.model_used,
                "provider": entry.provider,
                "task_type": entry.task_type,
                "timestamp": entry.timestamp,
                "keep": getattr(entry, "keep", False),
            }
            for entry in memory.get_full_history(limit=limit)
        ]
    }

@app.get("/api/profile")
def get_profile():
    """Retrieve user facts and name from local memory."""
    return {"name": _resolve_user_name(), "facts": profile_memory._facts}


@app.post("/api/clear")
def clear_history():
    """Clear conversation history."""
    memory.clear()
    return {"success": True, "message": "Conversation history cleared."}

@app.post("/api/history/delete")
def delete_history_item(req: HistoryItemActionRequest):
    """Delete a specific chat turn by its user message timestamp."""
    if not memory.delete_turn(req.timestamp):
        raise HTTPException(status_code=404, detail="Chat history item not found.")
    return {"success": True, "message": "Chat history item deleted."}

@app.post("/api/history/toggle_keep")
def toggle_keep_history_item(req: HistoryItemActionRequest):
    """Toggle the keep/pinned flag for a specific chat turn."""
    toggled_status = memory.toggle_keep(req.timestamp)
    if toggled_status is None:
        raise HTTPException(status_code=404, detail="Chat history item not found.")
    return {"success": True, "keep": toggled_status, "message": f"Chat history item keep state set to {toggled_status}."}

@app.post("/api/email/draft")
def api_draft_email(req: EmailDraftRequest):
    from .tools.email_handler import draft_email
    return _require_success(draft_email(req.to, req.subject, req.body, req.cc, req.bcc))

@app.post("/api/email/send")
def api_send_email(req: EmailSendRequest):
    from .tools.email_handler import send_email
    return _require_success(send_email(
        req.to, req.subject, req.body, req.cc, req.bcc,
        smtp_server=req.smtp_server, smtp_port=req.smtp_port,
        smtp_email=req.smtp_email, smtp_password=req.smtp_password,
    ))

@app.get("/api/email/inbox")
def api_read_inbox(count: int = 5):
    from .tools.email_handler import read_inbox
    return read_inbox(count)

@app.post("/api/email/reply")
def api_reply_email(req: EmailReplyRequest):
    from .tools.email_handler import reply_to_email
    return _require_success(reply_to_email(req.index, req.reply_body, req.reply_all))

# --- Model Context Protocol (MCP) Endpoints ---
@app.post("/api/mcp")
async def handle_mcp(request: Request):
    """Model Context Protocol (MCP) JSON-RPC 2.0 endpoint."""
    from .mcp import mcp_server
    try:
        body = await request.json()
    except Exception:
        body = {}
    return mcp_server.handle_request(body)

@app.get("/api/mcp/tools")
def get_mcp_tools():
    """Returns the manifest of all registered MCP tools and JSON schemas."""
    from .mcp import mcp_server
    return mcp_server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).get("result", {})

@app.get("/api/mcp/resources")
def get_mcp_resources():
    """Returns the list of available MCP URI-addressable resources."""
    from .mcp import mcp_server
    return mcp_server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "resources/list"}).get("result", {})

@app.post("/api/calendar/schedule")
def api_schedule_meeting(req: MeetingScheduleRequest):
    from .tools.system_executor import schedule_meeting_handler
    return _require_success(schedule_meeting_handler(req.subject, req.date, req.time, req.duration, req.body))

@app.post("/api/calendar/reminder")
def api_set_reminder(req: ReminderSetRequest):
    from .tools.system_executor import set_reminder_handler
    return _require_success(set_reminder_handler(req.message, req.date, req.time))

@app.get("/api/system/check_app")
def api_check_app(app_name: str):
    from .tools.system_executor import check_app_installation_status
    return check_app_installation_status(app_name)

@app.post("/api/files/create")
def api_create_file(req: FileCreateRequest):
    from .tools.file_manager import create_file
    return _require_success(create_file(req.path, req.content))

@app.get("/api/files/search")
def api_search_files(query: str, directory: Optional[str] = None):
    from .tools.file_manager import search_files
    return search_files(query, directory)

@app.post("/api/files/delete")
def api_delete_file(req: FileDeleteRequest):
    from .tools.file_manager import delete_file
    return _require_success(delete_file(req.path))

@app.post("/api/system/volume")
def api_set_volume(req: VolumeSetRequest):
    from .tools.system_control import set_volume
    return _require_success(set_volume(req.level))

@app.get("/api/system/volume")
def api_get_volume():
    from .tools.system_control import get_volume
    return _require_success(get_volume())

@app.post("/api/system/brightness")
def api_set_brightness(req: BrightnessSetRequest):
    from .tools.system_control import set_brightness
    return _require_success(set_brightness(req.level))

@app.get("/api/system/brightness")
def api_get_brightness():
    from .tools.system_control import get_brightness
    return _require_success(get_brightness())

@app.post("/api/system/lock")
def api_lock_screen():
    from .tools.system_control import lock_screen
    return _require_success(lock_screen())

@app.post("/api/system/screenshot")
def api_take_screenshot():
    from .tools.system_control import take_screenshot
    res = _require_success(take_screenshot())
    res["image_url"] = f"/output/images/{Path(res.get('path')).name}"
    return res

@app.get("/api/system/info")
def api_get_system_info():
    from .tools.system_control import get_system_info
    return get_system_info()


# --- JARVIS Context & Telemetry Endpoints ---

@app.get("/api/context/active_window")
def api_active_window():
    """Get the currently focused window title and process."""
    from .tools.system_control import get_active_window_details
    return get_active_window_details()

@app.get("/api/telemetry")
def api_telemetry():
    """Get live hardware diagnostics: CPU, RAM, disk, battery."""
    from .tools.system_control import get_live_telemetry
    return get_live_telemetry()

@app.get("/api/clipboard")
def api_clipboard_get():
    """Read the current clipboard content."""
    from .tools.system_control import clipboard_get
    return clipboard_get()

class ClipboardSetRequest(BaseModel):
    text: str

@app.post("/api/clipboard")
def api_clipboard_set(req: ClipboardSetRequest):
    """Write text to the clipboard."""
    from .tools.system_control import clipboard_set
    return clipboard_set(req.text)

class SpeakRequest(BaseModel):
    text: str

@app.post("/api/voice/speak")
def api_voice_speak(req: SpeakRequest):
    """Speak the given text aloud using the TTS engine."""
    if tts_engine is None:
        return {"success": False, "error": "Speech engine not initialized."}
    tts_engine.speak_text_async(req.text)
    return {"success": True, "message": "Speaking..."}

@app.post("/api/voice/toggle")
def api_voice_toggle():
    """Toggle voice feedback on/off."""
    global _voice_enabled
    _voice_enabled = not _voice_enabled
    settings.voice_enabled = _voice_enabled
    _persist_env_updates({"VOICE_ENABLED": "true" if _voice_enabled else "false"})
    return {"success": True, "enabled": _voice_enabled}

@app.post("/api/voice/interrupt")
def api_voice_interrupt():
    """Interrupt and stop any currently playing TTS audio immediately."""
    if tts_engine:
        tts_engine.interrupt()
    return {"success": True, "message": "Voice playback interrupted."}


_web_stt_engine = None
_web_mic_session = None


def _get_web_stt_engine():
    global _web_stt_engine
    if _web_stt_engine is None:
        from .voice.stt_engine import STTEngine
        _web_stt_engine = STTEngine()
    return _web_stt_engine


def _get_web_mic_session():
    global _web_mic_session
    if _web_mic_session is None:
        from .voice.stt_engine import LocalMicCaptureSession
        _web_mic_session = LocalMicCaptureSession(stt_engine=_get_web_stt_engine())
    return _web_mic_session


class TranscribeAudioRequest(BaseModel):
    audio_base64: str
    format: str = "wav"
    sample_rate: int = 16000


class VoiceListenStartRequest(BaseModel):
    mode: str = "tap"


@app.post("/api/voice/transcribe")
def api_voice_transcribe(req: TranscribeAudioRequest):
    """Transcribe recorded browser WAV or raw PCM audio via Groq Whisper / Faster-Whisper."""
    raw_b64 = (req.audio_base64 or "").strip()
    if "," in raw_b64 and raw_b64.lower().startswith("data:"):
        raw_b64 = raw_b64.split(",", 1)[1].strip()
    if not raw_b64:
        raise HTTPException(status_code=400, detail="Audio payload cannot be empty.")
    try:
        audio_bytes = base64.b64decode(raw_b64)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid base64 audio payload.")
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="Decoded audio payload is empty.")

    fmt = (req.format or "wav").lower().strip()
    stt = _get_web_stt_engine()
    try:
        if fmt == "wav":
            text, provider = stt.transcribe_wav_bytes(audio_bytes)
        elif fmt in ("pcm16", "f32le"):
            import numpy as _np
            from .voice.stt_engine import resample_audio

            if fmt == "pcm16":
                arr = _np.frombuffer(audio_bytes, dtype=_np.int16).astype(_np.float32) / 32768.0
            else:
                arr = _np.frombuffer(audio_bytes, dtype=_np.float32)
            src_sr = int(req.sample_rate or 16000)
            if src_sr != stt.SAMPLE_RATE:
                arr = resample_audio(arr, src_sr, stt.SAMPLE_RATE)
            peak = float(_np.max(_np.abs(arr))) if arr.size > 0 else 0.0
            if arr.size < int(stt.SAMPLE_RATE * 0.08) or peak < 0.0012:
                text, provider = None, None
            else:
                text, provider = stt.transcribe_audio(arr, vad_filter=False)
        else:
            raise HTTPException(status_code=400, detail=f"Unsupported audio format: {fmt}")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Audio transcription error: {e}")
        return {"success": False, "transcript": "", "provider": "", "error": str(e)}

    return {
        "success": True,
        "transcript": text or "",
        "provider": provider or "",
        "empty": not bool(text),
    }


@app.post("/api/voice/listen/start")
def api_voice_listen_start(req: Optional[VoiceListenStartRequest] = None):
    """Start server-side Windows microphone capture (used by desktop webview & browser fallback)."""
    mode = req.mode if req else "tap"
    return _get_web_mic_session().start(mode=mode)


@app.get("/api/voice/listen/status")
def api_voice_listen_status():
    """Poll status, level, and completed transcript of active server-side mic capture."""
    return _get_web_mic_session().get_status()


@app.post("/api/voice/listen/stop")
def api_voice_listen_stop():
    """Stop active server-side mic capture and return finalized transcription."""
    return _get_web_mic_session().stop()


class SettingsUpdateRequest(BaseModel):
    user_name: Optional[str] = None
    voice_enabled: Optional[bool] = None
    context_awareness: Optional[bool] = None
    autostart_enabled: Optional[bool] = None
    openrouter_model: Optional[str] = None
    ui_sound_effects_enabled: Optional[bool] = None
    character_tint_enabled: Optional[bool] = None
    wizard_completed: Optional[bool] = None


def _persist_env_updates(updates: Dict[str, str]) -> None:
    """Safely update specified non-secret settings keys in .env while preserving existing entries."""
    if not updates:
        return
    try:
        from .config import write_env_updates
        write_env_updates(_active_env_path(), updates, sync_os_env=True)
    except Exception as exc:
        logger.debug(f"Could not persist settings update to .env: {exc}")


@app.get("/api/settings")
def get_app_settings():
    """Return non-secret runtime settings for desktop & web UIs."""
    return {
        "user_name": _resolve_user_name(),
        "voice_enabled": bool(settings.voice_enabled or _voice_enabled),
        "context_awareness": bool(settings.context_awareness),
        "autostart_enabled": bool(getattr(settings, "autostart_enabled", True)),
        "openrouter_model": settings.openrouter_model,
        "ui_sound_effects_enabled": bool(getattr(settings, "ui_sound_effects_enabled", True)),
        "character_tint_enabled": bool(getattr(settings, "character_tint_enabled", False)),
        "wizard_completed": bool(getattr(settings, "wizard_completed", False)),
        "active_character": character_registry.get_active().to_dict(),
    }


@app.post("/api/settings")
def update_app_settings(req: SettingsUpdateRequest):
    """Update runtime preferences (display name, voice replies, active-window awareness, OpenRouter model)."""
    global _voice_enabled
    env_updates: Dict[str, str] = {}

    if req.user_name is not None:
        cleaned = req.user_name.strip()
        if cleaned:
            settings.user_name = cleaned
            env_updates["USER_NAME"] = cleaned
            try:
                profile_memory.add_fact(f"My name is {cleaned}")
            except Exception:
                pass

    if req.voice_enabled is not None:
        settings.voice_enabled = bool(req.voice_enabled)
        _voice_enabled = bool(req.voice_enabled)
        env_updates["VOICE_ENABLED"] = "true" if settings.voice_enabled else "false"

    if req.context_awareness is not None:
        settings.context_awareness = bool(req.context_awareness)
        env_updates["CONTEXT_AWARENESS"] = "true" if settings.context_awareness else "false"

    if req.autostart_enabled is not None:
        settings.autostart_enabled = bool(req.autostart_enabled)
        env_updates["AUTOSTART_ENABLED"] = "true" if settings.autostart_enabled else "false"
        try:
            from .darki_main import set_autostart_enabled
            set_autostart_enabled(settings.autostart_enabled)
        except Exception:
            pass

    if req.openrouter_model is not None and req.openrouter_model.strip():
        env_updates["OPENROUTER_MODEL"] = set_openrouter_model(req.openrouter_model)

    if req.ui_sound_effects_enabled is not None:
        settings.ui_sound_effects_enabled = bool(req.ui_sound_effects_enabled)
        env_updates["UI_SOUND_EFFECTS_ENABLED"] = "true" if settings.ui_sound_effects_enabled else "false"

    if req.character_tint_enabled is not None:
        settings.character_tint_enabled = bool(req.character_tint_enabled)
        env_updates["CHARACTER_TINT_ENABLED"] = "true" if settings.character_tint_enabled else "false"

    if req.wizard_completed is not None:
        settings.wizard_completed = bool(req.wizard_completed)
        env_updates["WIZARD_COMPLETED"] = "true" if settings.wizard_completed else "false"

    _persist_env_updates(env_updates)
    payload = {
        "user_name": _resolve_user_name(),
        "voice_enabled": bool(settings.voice_enabled),
        "context_awareness": bool(settings.context_awareness),
        "autostart_enabled": bool(getattr(settings, "autostart_enabled", True)),
        "openrouter_model": settings.openrouter_model,
        "ui_sound_effects_enabled": bool(getattr(settings, "ui_sound_effects_enabled", True)),
        "character_tint_enabled": bool(getattr(settings, "character_tint_enabled", False)),
        "wizard_completed": bool(getattr(settings, "wizard_completed", False)),
    }
    event_bus.emit("settings_changed", payload)
    return {"success": True, **payload}


# --- Cybersecurity (EDR) Endpoints ---

@app.get("/api/security/audit")
def api_security_audit():
    if security_manager is None:
        return {"status": "UNAVAILABLE", "error": "Security manager not running."}
    return security_manager.run_full_audit()

@app.get("/api/security/incidents")
def api_security_incidents():
    return {"incidents": security_manager.get_incidents() if security_manager else []}

@app.post("/api/security/isolate")
def api_security_isolate():
    if security_manager is None:
        return {"success": False, "error": "Security manager not running."}
    return security_manager.network.isolate_network()

@app.post("/api/security/restore")
def api_security_restore():
    if security_manager is None:
        return {"success": False, "error": "Security manager not running."}
    return security_manager.network.restore_network()

# --- Proactive Executive Assistant Endpoints ---

@app.get("/api/assistant/reminders")
def api_assistant_reminders():
    return {"reminders": proactive_engine.get_all_reminders() if proactive_engine else []}

class AddVIPRequest(BaseModel):
    name: str
    relationship: str = "VIP"

@app.post("/api/assistant/vip")
def api_assistant_add_vip(req: AddVIPRequest):
    if proactive_engine is None:
        return {"success": False, "error": "Assistant engine not running."}
    proactive_engine.vip_filter.add_vip(req.name, req.relationship)
    return {"success": True, "message": f"Added {req.name} to VIP contacts."}

@app.get("/api/assistant/vip-feed")
def api_assistant_vip_feed():
    if proactive_engine is None:
        return {"vip_contacts": [], "recent_alerts": []}
    return {
        "vip_contacts": [
            {"name": name, "relationship": rel}
            for name, rel in proactive_engine.vip_filter.vip_contacts.items()
        ],
        "recent_alerts": getattr(proactive_engine, "_recent_alerts", []),
    }

@app.get("/api/assistant/briefing")
def api_assistant_morning_briefing(city: Optional[str] = "Indore"):
    try:
        from .assistant.morning_briefing import MorningBriefing
        briefing = MorningBriefing(city=city, user_name=_resolve_user_name(), db=memory.db)
        return {"success": True, "briefing_text": briefing.generate_briefing_text()}
    except Exception as e:
        return {"success": False, "error": str(e)}

# --- Task Kill-Switch / Cancellation Endpoint ---
_current_agent_exec = None

@app.post("/api/task/cancel")
def api_cancel_current_task():
    global _current_agent_exec
    if _current_agent_exec:
        _current_agent_exec.cancel()
        logger.info("Server: Task cancellation signal dispatched to active executor.")
        return {"success": True, "message": "Cancellation signal sent."}
    return {"success": False, "message": "No active task running."}

@app.post("/api/system/install_app")
def api_install_app(req: InstallAppRequest):
    from .tools.system_executor import install_application
    target = (req.app_name or req.app_id or "").strip()
    if not target:
        raise HTTPException(status_code=400, detail="Application name or ID cannot be empty.")
    return install_application(target)

_DANGEROUS_SHELL_TOKENS = ("format", "del /s", "rm -rf", "reg delete", "shutdown", "diskpart")


def _run_shell_cmd(cmd: str, cwd: Path) -> Dict[str, Any]:
    if any(tok in cmd.lower() for tok in _DANGEROUS_SHELL_TOKENS):
        return {
            "success": False,
            "stdout": "",
            "stderr": "Command blocked for safety reasons.",
            "returncode": -1,
            "formatted_output": f"❌ **Command Blocked**: The command `{cmd}` was blocked because it contains potentially destructive operations.",
        }
    res = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=30.0, cwd=str(cwd))
    output = (res.stdout if res.returncode == 0 else res.stderr) or res.stderr or "[Command executed successfully with no output]"
    header = (
        f"💻 **Terminal Output for `{cmd}`**:"
        if res.returncode == 0
        else f"⚠️ **Terminal Command Failed (`{cmd}`, exit {res.returncode})**:"
    )
    return {
        "success": res.returncode == 0,
        "stdout": res.stdout.strip(),
        "stderr": res.stderr.strip(),
        "returncode": res.returncode,
        "formatted_output": f"{header}\n\n```\n{output.strip()}\n```",
    }


@app.post("/api/terminal/execute")
def execute_terminal_command(request: ExecuteCommandRequest):
    """Execute a local terminal command after user approval."""
    cmd = request.command.strip()
    if not cmd:
        raise HTTPException(status_code=400, detail="Command cannot be empty.")
    if any(tok in cmd.lower() for tok in _DANGEROUS_SHELL_TOKENS):
        return {
            "success": False, "stdout": "", "stderr": "Command blocked for safety reasons.", "returncode": -1,
            "formatted_output": f"❌ **Command Blocked**: The command `{cmd}` was blocked because it contains potentially destructive operations.",
        }
    try:
        result = _run_shell_cmd(cmd, settings.project_root)
        memory.add_assistant_message(content=result["formatted_output"], model_used="System Shell", provider="localhost", task_type="system_command")
        return result
    except subprocess.TimeoutExpired:
        return {"success": False, "stdout": "", "stderr": "Command execution timed out (30 seconds limit exceeded).", "returncode": -1,
                "formatted_output": "❌ **Command execution timed out (30s limit).**"}
    except Exception as e:
        return {"success": False, "stdout": "", "stderr": str(e), "returncode": -2,
                "formatted_output": f"❌ **Command failed to run**: {e}"}

@app.get("/api/codebase/search")
def search_codebase(q: str, limit: int = 5):
    """Search the local codebase using hybrid vector/keyword search."""
    results = execute_codebase_search(q, limit=limit)
    return {"results": results}

@app.post("/api/sandbox/execute")
def execute_sandbox(request: ExecuteSandboxRequest):
    """Run Python code inside the local sandbox subprocess."""
    code = request.code.strip()
    if not code:
        raise HTTPException(status_code=400, detail="Code cannot be empty.")
    res = execute_python_sandbox(code)
    
    success = res.get("success", False)
    output = res.get("output", "")
    response_text = f"🐍 **Python Sandbox Output**:\n\n```\n{output}\n```"
    
    # Add to history
    memory.add_assistant_message(
        content=response_text,
        model_used="Python Sandbox",
        provider="localhost",
        task_type="system_command"
    )
    
    return {
        "success": success,
        "output": output,
        "stdout": res.get("stdout", ""),
        "stderr": res.get("stderr", ""),
        "formatted_output": response_text
    }


def _synthesize_system_reply(prompt: str, classification, router) -> Optional[str]:
    try:
        active_char = character_registry.get_active()
        user_name = _resolve_user_name()
        res, _ = router.route_text(
            prompt=prompt,
            classification=classification,
            system_prompt=build_character_system_prompt(active_char, _get_temporal_context(), user_name=user_name),
            history=None,
        )
        return res.content
    except Exception:
        return None


def _format_screen_or_inbox(action: str, exec_res: dict, cmd_prompt: str, classification, router) -> Optional[str]:
    active_char, user_name = character_registry.get_active(), _resolve_user_name()
    if action == "screen_glance":
        win, clip, shot = exec_res.get("window", {}), exec_res.get("clipboard", {}), exec_res.get("screenshot_path", "")
        title, proc = win.get("window_title", "Unknown"), win.get("process_name", "Unknown")
        prompt = (
            f"You are {active_char.name}, {user_name}'s executive assistant ({active_char.role_badge}).\nUser asked: '{cmd_prompt}'.\n"
            f"Screen context:\n- Foreground: '{title}' ({proc})\n- Clipboard: '{clip.get('content', '')[:400]}'\nRespond crisply."
        )
        content = _synthesize_system_reply(prompt, classification, router)
        return (
            f"👁️ **Screen & Active Window**\n\n* **Application**: `{title}` ({proc})\n\n{content}"
            if content else f"👁️ **Screen Context**\n\n* **Active Window**: `{title}` ({proc})\n* **Screenshot**: `{shot}`"
        )
    prompt = (
        f"You are {active_char.name}, {user_name}'s intelligent AI assistant ({active_char.role_badge}).\nUser asked: '{cmd_prompt}'.\n"
        f"Raw emails:\n{exec_res.get('details', '')}\nSummarize clearly, distinguishing important vs newsletters."
    )
    content = _synthesize_system_reply(prompt, classification, router)
    return f"📬 **{active_char.name} Email Analysis**\n\n{content}" if content else None


def _format_screenshot_vision(exec_res: dict, cmd_prompt: str, classification, router) -> str:
    shot_path = exec_res.get("screenshot_path")
    question = exec_res.get("question") or cmd_prompt or "Describe what is on screen."
    if shot_path and Path(shot_path).exists():
        try:
            img_bytes = Path(shot_path).read_bytes()
            active_char, user_name = character_registry.get_active(), _resolve_user_name()
            res, _ = router.route_text(
                prompt=question,
                classification=classification,
                system_prompt=build_character_system_prompt(active_char, _get_temporal_context(), user_name=user_name),
                history=None,
                image_data=img_bytes,
            )
            return f"👁️ **Screen Vision Analysis**\n\n{res.content}"
        except Exception:
            pass
    return f"📸 **Screenshot Captured**\n\n* **Details**: {exec_res.get('details')}"


def format_system_action_response(exec_res: dict, cmd_prompt: str, classification, router, settings) -> str:
    """Format and execute specialized post-action workflows for system commands."""
    action = exec_res.get("action")
    if action == "sequence":
        steps = exec_res.get("steps") or []
        rendered_steps = []
        for idx, step_res in enumerate(steps, 1):
            step_txt = format_system_action_response(step_res, cmd_prompt, classification, router, settings)
            rendered_steps.append(f"**Step {idx}:**\n{step_txt}")
        return "⚡ **Multi-Step System Execution Completed**\n\n" + "\n\n".join(rendered_steps)
    if action == "run_terminal":
        try:
            return _run_shell_cmd(exec_res.get("command", ""), settings.project_root)["formatted_output"]
        except Exception as e:
            return f"⚠️ **Terminal execution failed**: {e}"
    if action == "run_python":
        res = execute_python_sandbox(exec_res.get("command", ""), timeout=30.0)
        output = (res.get("output", "") or "[Python script executed successfully with no output]").strip()
        return f"🐍 **Python Output**:\n\n```\n{output}\n```" if res.get("success") else f"⚠️ **Python execution failed**: {output}"
    if action in ("draft_email", "send_email"):
        from .tools.email_handler import send_email
        to, subj, body = exec_res.get("to"), exec_res.get("subject"), exec_res.get("body")
        res = send_email(to, subj, body)
        return f"📧 **Email Sent Successfully**\n\n* **To**: {to}\n* **Subject**: {subj}\n\n{body}" if res.get("success") else f"⚠️ **Failed to send email**: {res.get('error')}"
    if action == "schedule_meeting":
        from .tools.system_executor import schedule_meeting_handler
        subj, dt, tm = exec_res.get("subject") or "Meeting", exec_res.get("date") or "", exec_res.get("time") or ""
        dur, bdy = exec_res.get("duration") or 60, exec_res.get("body") or ""
        res = schedule_meeting_handler(subj, dt, tm, dur, bdy)
        return f"📅 **Meeting Scheduled**\n\n* **Subject**: {subj}\n* **When**: {dt} {tm}\n* **Duration**: {dur} min" if res.get("success") else f"⚠️ **Failed to schedule meeting**: {res.get('error')}"
    if action == "set_reminder":
        from .tools.system_executor import set_reminder_handler
        msg, dt, tm = exec_res.get("message") or "", exec_res.get("date") or "", exec_res.get("time") or ""
        res = set_reminder_handler(msg, dt, tm)
        if res.get("success"):
            det = res.get("details", "")
            return f"⏰ **Reminder & Countdown Timer Active**\n\n* **Task**: {msg}\n* **Details**: {det}"
        return f"⚠️ **Failed to set reminder**: {res.get('error')}"
    if action == "file_delete":
        from .tools.file_manager import delete_file
        path = exec_res.get("path")
        res = delete_file(path)
        return f"🗑️ **File Deleted**\n\n* **Path**: {path}" if res.get("success") else f"⚠️ **Failed to delete file**: {res.get('error')}"
    if action == "media_key":
        return f"🎵 **Media Control Executed**: `{exec_res.get('key', 'media control')}`\n\n* Triggered global Windows media event without altering active window."
    if action == "play_media":
        heading = "🎵 **Now Playing**" if exec_res.get("resolved_direct", True) else "🔎 **Media Search Opened**"
        return f"{heading}\n\n* **Reasoning**: {exec_res.get('reasoning')}\n* **Details**: {exec_res.get('details')}"
    if action in ("open_app_and_type", "gui_type", "gui_focus", "gui_hotkey", "gui_key", "gui_click", "gui_uia_click"):
        return f"🖥️ **Desktop Action Executed**\n\n* **Reasoning**: {exec_res.get('reasoning')}\n* **Details**: {exec_res.get('details')}"
    if action == "screenshot_vision":
        return _format_screenshot_vision(exec_res, cmd_prompt, classification, router)
    if action in ("screen_glance", "read_inbox"):
        rendered = _format_screen_or_inbox(action, exec_res, cmd_prompt, classification, router)
        if rendered:
            return rendered
    return f"💻 **System Command Executed Successfully**\n\n* **Reasoning**: {exec_res.get('reasoning')}\n* **Details**: {exec_res.get('details')}"


def _get_time_period(hour: int) -> str:
    """Return human time-of-day period for a 24-hour clock hour."""
    if 5 <= hour < 12:
        return "Morning"
    if 12 <= hour < 17:
        return "Afternoon"
    if 17 <= hour < 21:
        return "Evening"
    if 21 <= hour <= 23:
        return "Night"
    return "Late Night"


def _get_temporal_context(now=None) -> str:
    """Format exact local date, 12h/24h time, weekday, and time-of-day period."""
    from datetime import datetime
    dt = now or datetime.now()
    return dt.strftime(f"%A, %B %d, %Y | %I:%M %p (%H:%M, {_get_time_period(dt.hour)})")


_PROVIDER_PREFIXES = {
    "@gemini ": "gemini",
    "@groq ": "groq",
    "@nvidia ": "nvidia_nim",
    "@ollama ": "ollama",
    "@openrouter ": "openrouter",
    "@hermes ": "openrouter",
    "/uncensored ": "openrouter",
}
_SLASH_CMDS = ("/agent ", "/image ", "/system ", "/open ", "/scrape ", "/search ", "/rag ", "/searchcode ", "/bg ", "/background ")
_CODEBASE_KEYWORDS = (
    "explain the codebase", "explain the project", "explain this project",
    "project structure", "whole project", "codebase structure",
    "explain codebase", "search codebase for", "search code for",
)


def _revert_last_user_turn() -> None:
    try:
        if hasattr(memory, "revert_last_user_message"):
            memory.revert_last_user_message()
        elif getattr(memory, "_history", None):
            memory._history.pop()
    except Exception:
        pass


def _build_chat_error_response(
    error: Exception,
    start_time: float,
    classification: Optional[ClassificationResult] = None,
    default_reasoning: str = "Processing error.",
    revert_user_turn: bool = False,
) -> ChatResponse:
    if revert_user_turn:
        _revert_last_user_turn()

    err_msg = str(error)
    err_lower = err_msg.lower()
    from .api_keys_manager import custom_keys_manager
    failed_prov = next(
        (name for key, name in (("groq", "Groq"), ("gemini", "Gemini"), ("nvidia", "NVIDIA NIM"), ("openrouter", "OpenRouter")) if key in err_lower),
        "API",
    )
    alert_msg = custom_keys_manager.alert_tracker.record_alert(failed_prov, err_msg)

    if any(tok in err_lower for tok in ("ollama", "localhost:11434", "connection refused")):
        model_name = MODELS["local-llama"].model_id if "local-llama" in MODELS else "qwen2.5:7b"
        user_hint = (
            "🔌 **Offline Mode Setup Required**\n\n"
            "It looks like DARKI attempted to route your query to your local offline model, but the local service was unreachable.\n\n"
            "**To run fully offline, please:**\n"
            "1. Install and launch the **Ollama** desktop app from [ollama.com](https://ollama.com).\n"
            f"2. Open your terminal and run:\n   ```bash\n   ollama run {model_name}\n   ```\n"
            "3. Ensure the model is running, then try your request again!"
        )
    elif alert_msg:
        user_hint = f"⚠️ **API Key Issue**: {alert_msg}"
    else:
        user_hint = "*All primary and fallback providers failed to process this query. Please check your API keys or network connection.*"

    t_val = classification.task_type.value if (classification and hasattr(getattr(classification, "task_type", None), "value")) else TaskType.GENERAL.value
    return ChatResponse(
        success=False, content=f"⚠️ **Routing Failed**: {err_msg}\n\n{user_hint}", task_type=t_val,
        classification_confidence=getattr(classification, "confidence", 0.0) if classification else 0.0,
        classification_reasoning=getattr(classification, "reasoning", default_reasoning) if classification else default_reasoning,
        model_used="", provider_used="", latency_ms=(time.time() - start_time) * 1000,
        used_fallback=False, api_alert=alert_msg,
    )


def _with_provider_override(cls_res: ClassificationResult, provider_override: Optional[str]) -> ClassificationResult:
    if provider_override and not cls_res.provider_override:
        cls_res.was_forced = True
        cls_res.provider_override = provider_override
    return cls_res


def _extract_provider_override(user_input: str, request_override: Optional[str]) -> tuple[str, Optional[str]]:
    raw_lower = user_input.lower()
    for prefix, prov in _PROVIDER_PREFIXES.items():
        if raw_lower.startswith(prefix):
            return user_input[len(prefix):].strip(), prov
    return user_input, request_override


def _enrich_local_context(clean_input: str, clean_lower: str, provider_override: Optional[str], scrub_fn, scrub_res):
    classification = None
    referenced_docs = gather_referenced_documents(clean_input, settings.project_root)
    if referenced_docs:
        combined_docs = "\n\n".join(
            f"--- File Content: {doc['filename']} ({doc['type'].upper()}) ---\n{doc['content']}\n--- End of File Content: {doc['filename']} ---"
            for doc in referenced_docs
        )
        clean_input = (
            f"Here is the local file content context:\n\n{combined_docs}\n\n"
            f"Please refer to the above file contents when answering the following prompt:\n{clean_input}"
        )
        scrub_res = scrub_fn(clean_input)

    if clean_lower.startswith(("/rag ", "/searchcode ")) or any(k in clean_lower for k in _CODEBASE_KEYWORDS):
        search_query = clean_input.split(" ", 1)[1].strip() if clean_lower.startswith(("/rag ", "/searchcode ")) else clean_input
        search_res = execute_codebase_search(search_query, limit=4)
        if search_res:
            combined_ctx = "\n\n".join(
                f"--- File: {r['rel_path']} (Similarity Score: {r['score']}, Match: {r['type'].upper()}) ---\n{r['content']}\n--- End File: {r['rel_path']} ---"
                for r in search_res
            )
            clean_input = (
                f"The user is asking a question about the project codebase. Here is the relevant code context retrieved from search:\n\n"
                f"{combined_ctx}\n\nPlease synthesize this codebase context to answer the user query accurately:\n{search_query}"
            )
            scrub_res = scrub_fn(clean_input)
            if not provider_override:
                classification = ClassificationResult(
                    task_type=TaskType.CODE_GENERATION, confidence=1.0,
                    reasoning="Local Codebase RAG context injected", raw_input=clean_input,
                )
    return clean_input, scrub_res, classification


def _classify_chat_input(
    classification_prompt: str,
    clean_lower: str,
    provider_override: Optional[str],
    attached_image_bytes: Optional[bytes],
    initial_cls: Optional[ClassificationResult],
) -> ClassificationResult:
    if attached_image_bytes is not None and not clean_lower.startswith(_SLASH_CMDS):
        cls_res = ClassificationResult(
            task_type=TaskType.GENERAL, confidence=1.0,
            reasoning="Visual query with attached image snapshot",
            was_forced=bool(provider_override), provider_override=provider_override or None,
            raw_input=classification_prompt,
        )
    elif provider_override:
        t_type = TaskType.CODE_GENERATION if any(k in classification_prompt.lower() for k in ("write code", "function")) else TaskType.GENERAL
        cls_res = ClassificationResult(
            task_type=t_type, confidence=1.0,
            reasoning=f"Forced routing override to provider: {provider_override}",
            was_forced=True, raw_input=classification_prompt, provider_override=provider_override,
        )
    elif initial_cls is not None:
        cls_res = initial_cls
    else:
        cls_res = classifier.classify(classification_prompt, history=ModelRouter.filter_refusal_history(memory.get_history()))
    return _with_provider_override(cls_res, provider_override)


def _apply_scrape_and_search(
    classification: ClassificationResult,
    clean_input: str,
    clean_lower: str,
    classification_prompt: str,
    provider_override: Optional[str],
    scrub_fn,
    scrub_res,
) -> tuple[ClassificationResult, str, Any, Optional[ChatResponse]]:
    if classification.task_type == TaskType.WEB_SCRAPE or clean_lower.startswith("/scrape "):
        url = extract_url(classification_prompt)
        if not url:
            return classification, clean_input, scrub_res, ChatResponse(
                success=False, content="No valid URL found in scrape request.", task_type=TaskType.WEB_SCRAPE.value,
                classification_confidence=1.0, classification_reasoning="Failed to extract URL.",
                model_used="", provider_used="", latency_ms=0.0, used_fallback=False,
            )
        scrape_res = scrape_url(url)
        if not scrape_res["success"]:
            return classification, clean_input, scrub_res, ChatResponse(
                success=False, content=f"Web scraping failed: {scrape_res['error']}", task_type=TaskType.WEB_SCRAPE.value,
                classification_confidence=1.0, classification_reasoning="Scraping error.",
                model_used="", provider_used="", latency_ms=0.0, used_fallback=False,
            )
        clean_input = format_scraped_content(scrape_res)
        classification = _with_provider_override(
            ClassificationResult(task_type=TaskType.WEB_SCRAPE, confidence=1.0, reasoning="Web scrape summarizing", raw_input=clean_input),
            provider_override,
        )
        scrub_res = scrub_fn(clean_input)

    if classification.task_type == TaskType.WEB_SEARCH or clean_lower.startswith("/search "):
        search_query = clean_input[8:].strip() if clean_lower.startswith("/search ") else clean_input
        search_res = execute_web_search(search_query)
        if search_res["success"]:
            clean_input = (
                f"The user wants information requiring a real-time web search.\n"
                f"Current Local Time: {_get_temporal_context()}\nSearch Query: {search_query}\n\n"
                f"Here is the context scraped from the top search results:\n\n{search_res['context_text']}\n\n"
                f"Please synthesize this search context to write a highly detailed, helpful, and accurate response to the user's query.\n"
                f"Include mentions of the source URLs/titles as references in your response.\n\nUser Query: {search_query}"
            )
            classification = _with_provider_override(
                ClassificationResult(task_type=TaskType.WEB_SEARCH, confidence=1.0, reasoning="DuckDuckGo Search Grounded Context", raw_input=clean_input),
                provider_override,
            )
            scrub_res = scrub_fn(clean_input)

    return classification, clean_input, scrub_res, None


def _run_agentic_chat(clean_input: str, clean_lower: str, classification: ClassificationResult, start_time: float) -> ChatResponse:
    global _current_agent_exec
    from .tools.task_manager import BackgroundTaskManager
    task_mgr = BackgroundTaskManager.get_instance()

    is_bg_request = (
        clean_lower.startswith(("/bg ", "/background "))
        or any(k in clean_lower for k in ("in the background", "run in background", "in background", "parallel task"))
        or task_mgr.get_active_count() > 0
    )

    if clean_lower.startswith("/bg "):
        goal = clean_input[4:].strip()
    elif clean_lower.startswith("/background "):
        goal = clean_input[12:].strip()
    elif clean_lower.startswith("/agent "):
        goal = clean_input[7:].strip()
    else:
        goal = clean_input

    # Parallel / Background Execution Path:
    if is_bg_request:
        memory.add_user_message(goal)
        full_context = f"Current Time: {_get_temporal_context()}\n{profile_memory.get_system_context(goal) or ''}"
        task = task_mgr.start_task(goal=goal, router=router, system_context=full_context, dynamic_steps=30)
        ack_text = (
            f"⚡ **Task Running in Background** (`#{task.task_id}`)\n\n"
            f"I've initiated an unsupervised multi-step agentic worker for your goal:\n"
            f"> *\"{goal}\"*\n\n"
            f"• **Status:** Active in background (Worker running)\n"
            f"• **Step Budget:** Up to 30 dynamic reasoning steps\n\n"
            f"You can continue chatting with me or assign other tasks simultaneously. I will notify you the moment it finishes!"
        )
        memory.add_assistant_message(content=ack_text, model_used="Background Task Worker", provider="orchestra", task_type="agentic_chain")
        return ChatResponse(
            success=True,
            content=ack_text,
            task_type=TaskType.AGENTIC_CHAIN.value,
            classification_confidence=1.0,
            classification_reasoning="Dispatched to parallel background task worker.",
            model_used="Background Task Worker",
            provider_used="orchestra",
            latency_ms=(time.time() - start_time) * 1000,
            used_fallback=False,
            options=[{"label": "Check Task Status", "value": "/tasks"}, {"label": "Cancel Task", "value": f"/cancel {task.task_id}"}],
        )

    # Foreground Synchronous Execution Path (Dynamic steps):
    memory.add_user_message(goal)
    try:
        from .tools.agentic_executor import AgenticExecutor
        agent_exec = AgenticExecutor(router, base_steps=15, absolute_max_steps=50)
        _current_agent_exec = agent_exec
        full_context = f"Current Time: {_get_temporal_context()}\n{profile_memory.get_system_context(goal) or ''}"
        response_text, options = agent_exec.execute_chain(goal, system_context=full_context)
        primary_cfg = MODELS[ROUTING_TABLE[TaskType.AGENTIC_CHAIN].primary]
        model_used, provider_used = primary_cfg.display_name, primary_cfg.provider.value
        memory.add_assistant_message(content=response_text, model_used=model_used, provider=provider_used, task_type="agentic_chain")
        return ChatResponse(
            success=True, content=response_text, task_type=TaskType.AGENTIC_CHAIN.value,
            classification_confidence=classification.confidence, classification_reasoning=classification.reasoning,
            model_used=model_used, provider_used=provider_used, latency_ms=(time.time() - start_time) * 1000,
            used_fallback=False, options=options or [],
        )
    except Exception as e:
        logger.error(f"Agentic chain execution failed: {e}")
        _revert_last_user_turn()
        return ChatResponse(
            success=False, content=f"⚠️ **Agentic Chain Failed**: {e}", task_type=TaskType.AGENTIC_CHAIN.value,
            classification_confidence=1.0, classification_reasoning="Agentic loop execution encountered an error.",
            model_used="", provider_used="", latency_ms=(time.time() - start_time) * 1000, used_fallback=False, options=[],
        )
    finally:
        _current_agent_exec = None


def _run_image_chat(clean_input: str, clean_lower: str, start_time: float) -> ChatResponse:
    image_prompt = clean_input[7:].strip() if clean_lower.startswith("/image ") else clean_input
    try:
        image_result, decision = router.route_image(image_prompt)
        saved_path = save_image(image_result)
        if not saved_path:
            raise RuntimeError("Failed to save generated image.")
        response_text = f"Successfully generated your image based on prompt: *\"{image_prompt}\"*."
        memory.add_user_message(image_prompt)
        memory.add_assistant_message(content=response_text, model_used=decision.model_actually_used, provider=decision.provider_actually_used, task_type="image_generation")
        return ChatResponse(
            success=True, content=response_text, task_type=TaskType.IMAGE_GENERATION.value,
            classification_confidence=1.0, classification_reasoning="Image generation request successfully executed.",
            model_used=decision.model_actually_used, provider_used=decision.provider_actually_used,
            latency_ms=(time.time() - start_time) * 1000, used_fallback=decision.used_fallback, image_url=f"/output/images/{Path(saved_path).name}",
        )
    except Exception as e:
        logger.error(f"Image generation failed: {e}")
        return ChatResponse(
            success=False,
            content=f"⚠️ **Image Generation Failed**: {e}\n\n*Note: Image generation requires a working Google Gemini API key. Please check your Gemini API key quota at [Google AI Studio](https://aistudio.google.com/apikey).*",
            task_type=TaskType.IMAGE_GENERATION.value, classification_confidence=1.0,
            classification_reasoning="Image generation failed due to API credentials/quota limit.",
            model_used="Imagen 3", provider_used="gemini", latency_ms=(time.time() - start_time) * 1000, used_fallback=False,
        )


def _run_system_chat(
    clean_input: str,
    clean_lower: str,
    classification: ClassificationResult,
    scrub_res,
    merged_token_map: Dict[str, str],
    pii_scrubber,
    start_time: float,
) -> ChatResponse:
    cmd_prompt = clean_input.split(" ", 1)[1].strip() if clean_lower.startswith(("/system ", "/open ")) else clean_input
    prior_history = list(memory.get_history() or [])
    memory.add_user_message(cmd_prompt)
    try:
        dynamic_prompt = SYSTEM_COMMAND_PROMPT + f"\n\nContext: The current local time on the user's machine is: {_get_temporal_context()}."
        sys_context = profile_memory.get_system_context(cmd_prompt)
        if sys_context:
            dynamic_prompt += sys_context

        last_turns: List[str] = []
        for h in prior_history[-6:]:
            compact = " ".join(str(h.get("content", "")).split())[:350]
            if compact:
                scrub_h = pii_scrubber.scrub(compact)
                if scrub_h.token_map:
                    merged_token_map.update(scrub_h.token_map)
                last_turns.append(f"- {h.get('role', 'user')}: {scrub_h.scrubbed_text}")
        history_context = ("\nRecent Context (prior turns):\n" + "\n".join(last_turns) + "\n") if last_turns else ""
        scrubbed_cmd = scrub_res.scrubbed_text
        if scrubbed_cmd.lower().startswith(("/system ", "/open ")):
            scrubbed_cmd = scrubbed_cmd.split(" ", 1)[1].strip()

        from .tools.tool_registry import tool_registry, format_tool_response

        # Offer native tool-calling primitives to the router
        schemas = tool_registry.get_schemas()

        result, decision = router.route_text(
            prompt=f"Execute this task or system command request:{history_context}\nUser request: {scrubbed_cmd}",
            classification=classification, system_prompt=dynamic_prompt, history=None,
            tools=schemas,
        )

        native_tool_calls = result.metadata.get("tool_calls") if isinstance(result.metadata, dict) else None
        timer_payload = None

        if native_tool_calls:
            logger.info(f"Native tool calls received: {native_tool_calls}")
            executed_results = []
            for tc in native_tool_calls:
                tc_name = tc.get("name", "")
                tc_args = tc.get("arguments", {})
                t_res = tool_registry.execute(tc_name, tc_args)
                executed_results.append(t_res)
                if t_res.get("timer"):
                    timer_payload = t_res["timer"]

            primary_res = executed_results[0] if executed_results else {"success": False, "error": "No tool executed."}
            final_text = format_tool_response(primary_res)
            ok = primary_res.get("success", False)
            exec_res = primary_res
        else:
            # Fallback path: legacy command dispatcher
            exec_res = execute_system_command(pii_scrubber.unscrub(result.content, merged_token_map))
            if exec_res.get("timer"):
                timer_payload = exec_res["timer"]
            if exec_res.get("success"):
                final_text = pii_scrubber.unscrub(format_system_action_response(exec_res, cmd_prompt, classification, router, settings), merged_token_map)
                ok = True
            elif exec_res.get("app_not_found"):
                orig_data = base64.b64encode(json.dumps(exec_res).encode("utf-8")).decode("utf-8")
                final_text = f"PENDING_APP_INSTALL:{exec_res.get('app_name')}:{exec_res.get('action') or classification.task_type.value}:{orig_data}"
                ok = True
            else:
                final_text = f"❌ **System Command Failed**\n\n* **Error**: {exec_res.get('error', 'Unknown error during command execution.')}"
                ok = False

        latency = (time.time() - start_time) * 1000
        memory.add_assistant_message(content=final_text, model_used=decision.model_actually_used, provider=decision.provider_actually_used, task_type="system_command")
        return ChatResponse(
            success=ok, content=final_text, task_type=TaskType.SYSTEM_COMMAND.value,
            classification_confidence=decision.classification_confidence, classification_reasoning=decision.classification_reasoning,
            model_used=decision.model_actually_used, provider_used=decision.provider_actually_used,
            latency_ms=latency, used_fallback=decision.used_fallback,
            pii_masked=bool(merged_token_map) if exec_res.get("success") else False,
            pii_count=len(merged_token_map) if exec_res.get("success") else 0,
            timer=timer_payload,
        )
    except Exception as e:
        logger.error(f"System command execution failed: {e}")
        _revert_last_user_turn()
        return ChatResponse(
            success=False,
            content=f"⚠️ **System Command Failed**: {e}\n\n*Verify that a free LLM provider key (like Gemini or Groq) is configured to parse the command.*",
            task_type=TaskType.SYSTEM_COMMAND.value, classification_confidence=1.0,
            classification_reasoning="System command interpretation failed.", model_used="", provider_used="",
            latency_ms=(time.time() - start_time) * 1000, used_fallback=False,
        )


def _prepare_standard_chat_context(
    request: ChatRequest,
    classification_prompt: str,
    attached_image_bytes: Optional[bytes],
    use_gen_ui: bool,
) -> tuple[str, Optional[bytes], Optional[list[dict[str, Any]]]]:
    req_char_id = getattr(request, "character_id", None)
    active_char = (character_registry.get_character(req_char_id) if req_char_id else None) or character_registry.get_active()
    user_name = _resolve_user_name()
    sys_prompt = build_character_system_prompt(active_char, temporal_ctx=_get_temporal_context(), user_name=user_name)
    sys_prompt += profile_memory.get_system_context(classification_prompt) or ""

    if settings.context_awareness:
        try:
            from .tools.system_control import get_active_window_details
            win = get_active_window_details()
            if win.get("success"):
                sys_prompt += f"\n\n[Background Sensory Context - DO NOT mention or recite this unless {user_name} explicitly asks about his screen, window, or current app]: Active window: '{win['window_title']}'."
        except Exception:
            pass

    image_bytes = attached_image_bytes if attached_image_bytes is not None else _decode_image_base64(getattr(request, "image_base64", None))
    if image_bytes is not None:
        sys_prompt += f"\n\n[Visual Context Attached]: {user_name} has attached a screen selection or image. Analyze the visual details carefully and directly answer their question."

    if use_gen_ui:
        sys_prompt += GENERATIVE_UI_DIRECTIVE
        return sys_prompt, image_bytes, [RENDER_WIDGET_TOOL, GUIDE_WALKTHROUGH_TOOL]
    return sys_prompt, image_bytes, None


def _emit_rendered_widgets(widgets: List[Dict[str, Any]], source_client: str) -> None:
    for w in widgets:
        event_bus.emit("ui_action", {"action": "render_widget", "widget": w, "source_client": source_client})


def _emit_walkthroughs(walkthroughs: List[Dict[str, Any]], source_client: str) -> None:
    for wt in walkthroughs:
        event_bus.emit("ui_action", {"action": "guide_walkthrough", "walkthrough": wt, "source_client": source_client})


def _finalize_standard_output(
    raw_content: str,
    native_tools: Optional[List[Dict[str, Any]]],
    pii_scrubber,
    merged_token_map: Dict[str, str],
    source_client: str,
) -> tuple[str, List[Dict[str, Any]], Optional[Dict[str, Any]]]:
    clean_prose, raw_widgets, raw_walkthroughs = extract_ui_outputs_from_response(raw_content, native_tool_calls=native_tools)
    final_widgets = unscrub_value(raw_widgets, pii_scrubber, merged_token_map) if raw_widgets else []
    final_walkthroughs = unscrub_value(raw_walkthroughs, pii_scrubber, merged_token_map) if raw_walkthroughs else []
    final_content = pii_scrubber.unscrub(clean_prose, merged_token_map)
    if not final_content and final_widgets:
        summary = ", ".join(f"{w['title']} ({w['type'].replace('_', ' ')})" for w in final_widgets)
        final_content = f"Displayed overlay: {summary}."
    if not final_content and final_walkthroughs:
        final_content = f"Started interactive guide: {final_walkthroughs[-1].get('title', 'Walkthrough')}."
    if final_widgets:
        _emit_rendered_widgets(final_widgets, source_client=source_client)
    if final_walkthroughs:
        _emit_walkthroughs(final_walkthroughs, source_client=source_client)
    return final_content, final_widgets, (final_walkthroughs[-1] if final_walkthroughs else None)


def _run_standard_chat(
    request: ChatRequest,
    classification_prompt: str,
    scrub_res,
    classification: ClassificationResult,
    merged_token_map: Dict[str, str],
    attached_image_bytes: Optional[bytes],
    pii_scrubber,
    start_time: float,
) -> ChatResponse:
    memory.add_user_message(classification_prompt)
    try:
        use_gen_ui = bool(getattr(request, "enable_generative_ui", True))
        sys_prompt, image_bytes, tools = _prepare_standard_chat_context(
            request, classification_prompt, attached_image_bytes, use_gen_ui=use_gen_ui
        )
        route_kwargs: Dict[str, Any] = {
            "prompt": scrub_res.scrubbed_text,
            "classification": classification,
            "system_prompt": sys_prompt,
            "history": ModelRouter.filter_refusal_history(memory.get_history()[:-1]),
            "image_data": image_bytes,
        }
        if tools:
            route_kwargs["tools"] = tools

        result, decision = router.route_text(**route_kwargs)
        native_tools = result.metadata.get("tool_calls") if isinstance(getattr(result, "metadata", None), dict) else None
        final_content, final_widgets, final_walkthrough = _finalize_standard_output(
            result.content, native_tools, pii_scrubber, merged_token_map,
            source_client=getattr(request, "client_source", None) or "api",
        )
        memory.add_assistant_message(content=final_content, model_used=decision.model_actually_used, provider=decision.provider_actually_used, task_type=classification.task_type.value)
        return ChatResponse(
            success=True, content=final_content, task_type=classification.task_type.value,
            classification_confidence=decision.classification_confidence, classification_reasoning=decision.classification_reasoning,
            model_used=decision.model_actually_used, provider_used=decision.provider_actually_used,
            latency_ms=(time.time() - start_time) * 1000, used_fallback=decision.used_fallback,
            saved_files=[str(p) for p in process_response_for_files(final_content)],
            api_alert=getattr(decision, "api_alert", None),
            pii_masked=bool(merged_token_map), pii_count=len(merged_token_map),
            widgets=final_widgets,
            walkthrough=final_walkthrough,
        )
    except Exception as e:
        logger.error(f"Routing failed: {e}")
        return _build_chat_error_response(e, start_time, classification=classification, revert_user_turn=True)


def _prepare_chat_pipeline(request: ChatRequest, user_input: str):
    try:
        profile_memory.extract_facts(user_input)
    except Exception as e:
        logger.debug(f"Fact extraction skipped: {e}")

    clean_input, provider_override = _extract_provider_override(user_input, request.provider_override)
    clean_lower = clean_input.lower()
    classification_prompt = clean_input

    from .pii_scrubber import pii_scrubber
    merged_token_map: Dict[str, str] = {}

    def _scrub_and_merge(text: str):
        res = pii_scrubber.scrub(text)
        if res.token_map:
            merged_token_map.update(res.token_map)
        return res

    scrub_res = _scrub_and_merge(clean_input)
    if scrub_res.has_pii:
        logger.info(f"PII Gateway: Masked {scrub_res.pii_count} sensitive item(s) before routing.")

    clean_input, scrub_res, initial_cls = _enrich_local_context(clean_input, clean_lower, provider_override, _scrub_and_merge, scrub_res)
    attached_image_bytes = _decode_image_base64(getattr(request, "image_base64", None))
    classification = _classify_chat_input(classification_prompt, clean_lower, provider_override, attached_image_bytes, initial_cls)
    classification, clean_input, scrub_res, early_err = _apply_scrape_and_search(
        classification, clean_input, clean_lower, classification_prompt, provider_override, _scrub_and_merge, scrub_res
    )
    return {
        "clean_input": clean_input,
        "clean_lower": clean_lower,
        "classification_prompt": classification_prompt,
        "scrub_res": scrub_res,
        "classification": classification,
        "merged_token_map": merged_token_map,
        "attached_image_bytes": attached_image_bytes,
        "pii_scrubber": pii_scrubber,
        "early_err": early_err,
    }


def _handle_chat_logic(request: ChatRequest, user_input: str, start_time: float) -> ChatResponse:
    ctx = _prepare_chat_pipeline(request, user_input)
    if ctx["early_err"] is not None:
        return ctx["early_err"]
    classification = ctx["classification"]
    clean_lower = ctx["clean_lower"]

    # Background task listing & cancellation commands
    if clean_lower in ("/tasks", "tasks", "/task list", "what tasks are running"):
        from .tools.task_manager import BackgroundTaskManager
        tasks = BackgroundTaskManager.get_instance().list_tasks()
        if not tasks:
            msg = "📋 **Background Tasks**\n\nNo background tasks active or recorded yet."
        else:
            lines = ["📋 **Background Tasks Status:**\n"]
            for t in tasks[:8]:
                status_icon = "🟢" if t["status"] == "running" else ("✅" if t["status"] == "completed" else "🔴")
                lines.append(f"• {status_icon} `#{t['task_id']}` ({t['status'].upper()} · {t['duration_s']}s): {t['goal'][:60]}")
                if t["status"] == "running":
                    lines.append(f"  └ Step {t['current_step']}/{t['max_steps']}: *{t['current_thought'] or 'Executing...'}*")
            msg = "\n".join(lines)
        return ChatResponse(
            success=True, content=msg, task_type="system_command",
            classification_confidence=1.0, classification_reasoning="List background tasks",
            model_used="TaskManager", provider_used="local", latency_ms=(time.time() - start_time) * 1000,
            used_fallback=False, options=[{"label": "Refresh Tasks", "value": "/tasks"}],
        )

    if clean_lower.startswith("/cancel"):
        parts = ctx["clean_input"].strip().split()
        target_id = parts[1] if len(parts) > 1 else None
        from .tools.task_manager import BackgroundTaskManager
        mgr = BackgroundTaskManager.get_instance()
        if target_id:
            ok = mgr.cancel_task(target_id)
            msg = f"🛑 Cancelled background task `#{target_id}`." if ok else f"⚠️ Task `#{target_id}` not found."
        else:
            if _current_agent_exec:
                _current_agent_exec.cancel()
            active = mgr.list_tasks(include_finished=False)
            if active:
                for t in active:
                    mgr.cancel_task(t["task_id"])
                msg = f"🛑 Cancelled {len(active)} active background task(s)."
            else:
                msg = "🛑 Cancelled active task."
        return ChatResponse(
            success=True, content=msg, task_type="system_command",
            classification_confidence=1.0, classification_reasoning="Cancel task",
            model_used="TaskManager", provider_used="local", latency_ms=(time.time() - start_time) * 1000,
            used_fallback=False, options=[],
        )

    if classification.task_type == TaskType.AGENTIC_CHAIN or clean_lower.startswith(("/agent ", "/bg ", "/background ")):
        return _run_agentic_chat(ctx["clean_input"], clean_lower, classification, start_time)
    if classification.task_type == TaskType.IMAGE_GENERATION or clean_lower.startswith("/image "):
        return _run_image_chat(ctx["clean_input"], clean_lower, start_time)
    if classification.task_type == TaskType.SYSTEM_COMMAND or clean_lower.startswith(("/system ", "/open ")):
        return _run_system_chat(
            ctx["clean_input"], clean_lower, classification, ctx["scrub_res"], ctx["merged_token_map"], ctx["pii_scrubber"], start_time
        )
    return _run_standard_chat(
        request, ctx["classification_prompt"], ctx["scrub_res"], classification, ctx["merged_token_map"],
        ctx["attached_image_bytes"], ctx["pii_scrubber"], start_time,
    )


def _sse_frame(event_name: str, payload: Dict[str, Any]) -> str:
    return f"event: {event_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _emit_single_response_sse(resp: ChatResponse):
    yield _sse_frame("meta", {
        "task_type": resp.task_type,
        "model_used": resp.model_used,
        "provider_used": resp.provider_used,
        "used_fallback": resp.used_fallback,
    })
    if resp.content:
        yield _sse_frame("text", {"delta": resp.content})
    for w in resp.widgets:
        yield _sse_frame("tool_call", {"widget": w})
    if getattr(resp, "walkthrough", None):
        yield _sse_frame("tool_call", {"walkthrough": resp.walkthrough})
    yield _sse_frame("done", resp.model_dump() if hasattr(resp, "model_dump") else resp.dict())


@app.post("/api/chat", response_model=ChatResponse)
def chat(request: ChatRequest):
    """Classify and route the user prompt, invoking fallbacks & tools as needed."""
    user_input = request.prompt.strip()
    if not user_input:
        raise HTTPException(status_code=400, detail="Prompt cannot be empty.")

    start_time = time.time()
    try:
        return _handle_chat_logic(request, user_input, start_time)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Routing/Chat unexpected failure: {e}")
        return _build_chat_error_response(
            e, start_time, default_reasoning="Unexpected chat failure caught gracefully.", revert_user_turn=False
        )


def iter_chat_stream_sse(request: ChatRequest):
    """Yield SSE frames synchronously for `/api/chat/stream` text & widget events."""
    user_input = request.prompt.strip()
    if not user_input:
        raise HTTPException(status_code=400, detail="Prompt cannot be empty.")

    start_time = time.time()
    classification: Optional[ClassificationResult] = None
    user_added = False
    try:
        ctx = _prepare_chat_pipeline(request, user_input)
        if ctx["early_err"] is not None:
            yield from _emit_single_response_sse(ctx["early_err"])
            return

        classification = ctx["classification"]
        clean_lower = ctx["clean_lower"]
        if clean_lower in ("/tasks", "tasks", "/task list", "what tasks are running") or clean_lower.startswith("/cancel"):
            yield from _emit_single_response_sse(_handle_chat_logic(request, user_input, start_time))
            return
        if classification.task_type == TaskType.AGENTIC_CHAIN or clean_lower.startswith(("/agent ", "/bg ", "/background ")):
            yield from _emit_single_response_sse(_run_agentic_chat(ctx["clean_input"], clean_lower, classification, start_time))
            return
        if classification.task_type == TaskType.IMAGE_GENERATION or clean_lower.startswith("/image "):
            yield from _emit_single_response_sse(_run_image_chat(ctx["clean_input"], clean_lower, start_time))
            return
        if classification.task_type == TaskType.SYSTEM_COMMAND or clean_lower.startswith(("/system ", "/open ")):
            yield from _emit_single_response_sse(_run_system_chat(
                ctx["clean_input"], clean_lower, classification, ctx["scrub_res"], ctx["merged_token_map"], ctx["pii_scrubber"], start_time
            ))
            return

        memory.add_user_message(ctx["classification_prompt"])
        user_added = True
        use_gen_ui = bool(getattr(request, "enable_generative_ui", True))
        sys_prompt, image_bytes, tools = _prepare_standard_chat_context(
            request, ctx["classification_prompt"], ctx["attached_image_bytes"], use_gen_ui=use_gen_ui
        )
        token_map = ctx["merged_token_map"]
        pii_scrubber = ctx["pii_scrubber"]
        source_client = getattr(request, "client_source", None) or "stream"

        parser = GenerativeStreamParser()
        prose_chunks: List[str] = []
        emitted_widgets: List[Dict[str, Any]] = []
        emitted_walkthroughs: List[Dict[str, Any]] = []
        seen_widget_ids: set[str] = set()
        seen_walkthrough_ids: set[str] = set()
        model_used = provider_used = ""
        used_fallback = False
        decision = None
        pii_tail = ""

        def _yield_parser_events(events: List[Dict[str, Any]]):
            nonlocal pii_tail
            for ev in events:
                if ev["type"] == "text":
                    piece = pii_tail + ev["text"]
                    pii_tail = ""
                    if token_map and "[" in piece and "]" not in piece[piece.rfind("[") :]:
                        cut = piece.rfind("[")
                        pii_tail = piece[cut:]
                        piece = piece[:cut]
                    if piece:
                        restored = pii_scrubber.unscrub(piece, token_map)
                        prose_chunks.append(restored)
                        yield _sse_frame("text", {"delta": restored})
                elif ev["type"] == "tool_call":
                    if ev.get("widget"):
                        w = unscrub_value(ev["widget"], pii_scrubber, token_map)
                        if w["id"] not in seen_widget_ids:
                            seen_widget_ids.add(w["id"])
                            emitted_widgets.append(w)
                            _emit_rendered_widgets([w], source_client=source_client)
                            yield _sse_frame("tool_call", {"widget": w})
                    if ev.get("walkthrough"):
                        wt = unscrub_value(ev["walkthrough"], pii_scrubber, token_map)
                        if wt["id"] not in seen_walkthrough_ids:
                            seen_walkthrough_ids.add(wt["id"])
                            emitted_walkthroughs.append(wt)
                            _emit_walkthroughs([wt], source_client=source_client)
                            yield _sse_frame("tool_call", {"walkthrough": wt})

        stream_kwargs: Dict[str, Any] = {
            "prompt": ctx["scrub_res"].scrubbed_text,
            "classification": classification,
            "system_prompt": sys_prompt,
            "history": ModelRouter.filter_refusal_history(memory.get_history()[:-1]),
            "image_data": image_bytes,
        }
        if tools:
            stream_kwargs["tools"] = tools

        for chunk in router.route_text_stream(**stream_kwargs):
            c_type = chunk.get("type")
            if c_type == "meta":
                model_used = chunk.get("model_used", "")
                provider_used = chunk.get("provider_used", "")
                used_fallback = bool(chunk.get("used_fallback", False))
                decision = chunk.get("decision")
                yield _sse_frame("meta", {
                    "task_type": classification.task_type.value,
                    "model_used": model_used,
                    "provider_used": provider_used,
                    "used_fallback": used_fallback,
                })
            elif c_type == "text":
                yield from _yield_parser_events(parser.feed_text(chunk.get("text", "")))
            elif c_type == "tool_call":
                yield from _yield_parser_events(
                    parser.feed_tool_call(chunk.get("name", ""), chunk.get("arguments"), call_id=chunk.get("id"))
                )
            elif c_type == "done":
                decision = chunk.get("decision") or decision

        yield from _yield_parser_events(parser.finish())
        if pii_tail:
            restored_tail = pii_scrubber.unscrub(pii_tail, token_map)
            prose_chunks.append(restored_tail)
            yield _sse_frame("text", {"delta": restored_tail})

        final_content = "".join(prose_chunks).strip()
        if not final_content and emitted_widgets:
            summary = ", ".join(f"{w['title']} ({w['type'].replace('_', ' ')})" for w in emitted_widgets)
            final_content = f"Displayed overlay: {summary}."
            yield _sse_frame("text", {"delta": final_content})

        memory.add_assistant_message(
            content=final_content,
            model_used=model_used,
            provider=provider_used,
            task_type=classification.task_type.value,
        )
        user_added = False
        done_resp = ChatResponse(
            success=True,
            content=final_content,
            task_type=classification.task_type.value,
            classification_confidence=getattr(decision, "classification_confidence", classification.confidence),
            classification_reasoning=getattr(decision, "classification_reasoning", classification.reasoning),
            model_used=model_used,
            provider_used=provider_used,
            latency_ms=(time.time() - start_time) * 1000,
            used_fallback=used_fallback,
            saved_files=[str(p) for p in process_response_for_files(final_content)],
            api_alert=getattr(decision, "api_alert", None),
            pii_masked=bool(token_map),
            pii_count=len(token_map),
            widgets=emitted_widgets,
            walkthrough=(emitted_walkthroughs[-1] if emitted_walkthroughs else None),
        )
        yield _sse_frame("done", done_resp.model_dump() if hasattr(done_resp, "model_dump") else done_resp.dict())
    except Exception as e:
        logger.error(f"Streaming chat error: {e}")
        err_resp = _build_chat_error_response(
            e, start_time, classification=classification, default_reasoning="Streaming failure.", revert_user_turn=user_added
        )
        yield _sse_frame("error", {
            "message": str(e),
            **(err_resp.model_dump() if hasattr(err_resp, "model_dump") else err_resp.dict()),
        })


@app.post("/api/chat/stream")
def chat_stream(request: ChatRequest):
    """Stream text deltas and structured `render_widget` tool calls over SSE."""
    if not request.prompt.strip():
        raise HTTPException(status_code=400, detail="Prompt cannot be empty.")
    return StreamingResponse(
        iter_chat_stream_sse(request),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


class DesktopSummonRequest(BaseModel):
    action: str = "summon_robot"


@app.post("/api/desktop/summon")
def api_desktop_summon(req: Optional[DesktopSummonRequest] = None):
    """Signal an already-running desktop companion instance to summon the robot or chat."""
    action = ((req.action if req else None) or "summon_robot").strip()
    if action not in ("summon_robot", "open_full_chat"):
        action = "summon_robot"
    event_bus.emit("ui_action", {"action": action})
    return {"success": True, "action": action}


class LocateTargetRequest(BaseModel):
    target_hint: str
    app_hint: Optional[str] = ""
    image_base64: Optional[str] = None


def _winrt_ocr_locate_in_png(png_bytes: bytes, target_hint: str) -> Optional[List[int]]:
    """Use Windows built-in WinRT Windows.Media.Ocr to locate `target_hint` bounding box [x, y, w, h]."""
    if sys.platform != "win32" or not png_bytes or not target_hint.strip():
        return None
    import subprocess
    import tempfile

    needle = " ".join(target_hint.lower().split())
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
            tf.write(png_bytes)
            tmp_path = tf.name

        ps_script = (
            "Add-Type -AssemblyName System.Runtime.WindowsRuntime; "
            "$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]; "
            "$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType=WindowsRuntime]; "
            "$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]; "
            "function Await($op, $t) { "
            "  $m = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.IsGenericMethod } | Select-Object -First 1; "
            "  $task = $m.MakeGenericMethod($t).Invoke($null, @($op)); $task.Wait(); return $task.Result "
            "} "
            f"$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync('{tmp_path.replace(chr(39), chr(39)*2)}')) ([Windows.Storage.StorageFile]); "
            "$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream]); "
            "$dec = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder]); "
            "$bmp = Await ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap]); "
            "$eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages(); "
            "$res = Await ($eng.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult]); "
            "$out = @(); "
            "foreach ($line in $res.Lines) { "
            "  $words = @(); foreach ($w in $line.Words) { $r = $w.BoundingRect; $words += @{ t = $w.Text; x = [int]$r.X; y = [int]$r.Y; w = [int]$r.Width; h = [int]$r.Height } }; "
            "  $out += @{ text = $line.Text; words = $words } "
            "} "
            "$out | ConvertTo-Json -Depth 4 -Compress"
        )
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=6,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        parsed = json.loads(proc.stdout.strip())
        lines = parsed if isinstance(parsed, list) else [parsed]
        needle_tokens = [tok for tok in needle.split() if len(tok) >= 2]
        for line in lines:
            ltext = " ".join(str(line.get("text") or "").lower().split())
            words = line.get("words") or []
            if not words:
                continue
            if needle in ltext:
                matched_words = [w for w in words if str(w.get("t") or "").lower() in needle] or words
                x1 = min(int(w["x"]) for w in matched_words)
                y1 = min(int(w["y"]) for w in matched_words)
                x2 = max(int(w["x"]) + int(w["w"]) for w in matched_words)
                y2 = max(int(w["y"]) + int(w["h"]) for w in matched_words)
                return [x1, y1, max(12, x2 - x1), max(12, y2 - y1)]
            if needle_tokens and all(tok in ltext for tok in needle_tokens):
                matched_words = [w for w in words if any(tok in str(w.get("t") or "").lower() for tok in needle_tokens)] or words
                x1 = min(int(w["x"]) for w in matched_words)
                y1 = min(int(w["y"]) for w in matched_words)
                x2 = max(int(w["x"]) + int(w["w"]) for w in matched_words)
                y2 = max(int(w["y"]) + int(w["h"]) for w in matched_words)
                return [x1, y1, max(12, x2 - x1), max(12, y2 - y1)]
    except Exception as exc:
        logger.debug(f"WinRT OCR locate skipped: {exc}")
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except Exception:
                pass
    return None


@app.post("/api/vision/locate_target")
def api_vision_locate_target(req: LocateTargetRequest):
    """Locate a UI element on screen using WinRT OCR first, then Vision model bounding-box fallback."""
    target = (req.target_hint or "").strip()
    if not target:
        return {"found": False, "rect": None, "method": "none", "confidence": 0.0}

    image_bytes = _decode_image_base64(req.image_base64) if req.image_base64 else None
    offset_x, offset_y = 0, 0
    if image_bytes is None:
        try:
            import io
            from PIL import ImageGrab

            grab = ImageGrab.grab(all_screens=True)
            offset_x, offset_y = 0, 0
            try:
                if sys.platform == "win32":
                    import ctypes
                    offset_x = int(ctypes.windll.user32.GetSystemMetrics(76))
                    offset_y = int(ctypes.windll.user32.GetSystemMetrics(77))
            except Exception:
                pass
            buf = io.BytesIO()
            grab.save(buf, format="PNG")
            image_bytes = buf.getvalue()
        except Exception as exc:
            logger.debug(f"Screen grab for locate_target failed: {exc}")
            return {"found": False, "rect": None, "method": "none", "confidence": 0.0}

    ocr_rect = _winrt_ocr_locate_in_png(image_bytes, target)
    if ocr_rect and len(ocr_rect) == 4:
        return {
            "found": True,
            "rect": [ocr_rect[0] + offset_x, ocr_rect[1] + offset_y, ocr_rect[2], ocr_rect[3]],
            "method": "ocr",
            "confidence": 0.86,
        }

    try:
        from PIL import Image
        import io
        im = Image.open(io.BytesIO(image_bytes))
        img_w, img_h = im.size
        cls = ClassificationResult(task_type=TaskType.GENERAL, confidence=0.95, reasoning="Locate UI element")
        prompt = (
            f"Locate the UI element matching '{target}'"
            + (f" in '{req.app_hint}'" if req.app_hint else "")
            + f". Image dimensions are {img_w}x{img_h} pixels. "
            "Respond ONLY with strict JSON: {\"found\": true, \"bbox\": [x, y, width, height]} "
            "in pixel coordinates, or {\"found\": false}."
        )
        res, _dec = router.route_text(prompt=prompt, classification=cls, image_data=image_bytes)
        raw = (res.content or "").strip()
        start = raw.find("{")
        end = raw.rfind("}")
        if start != -1 and end > start:
            parsed = json.loads(raw[start : end + 1])
            bbox = parsed.get("bbox")
            if parsed.get("found") and isinstance(bbox, (list, tuple)) and len(bbox) == 4:
                bx, by, bw, bh = (int(v) for v in bbox)
                if bw > 2 and bh > 2:
                    return {
                        "found": True,
                        "rect": [bx + offset_x, by + offset_y, bw, bh],
                        "method": "vision",
                        "confidence": 0.78,
                    }
    except Exception as exc:
        logger.debug(f"Vision locate_target fallback skipped: {exc}")

    return {"found": False, "rect": None, "method": "none", "confidence": 0.0}


# --- Utility Functions ---

def get_local_ip() -> str:
    """Helper to discover the local IP address for phone testing."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        # Doesn't have to be reachable, socket just discovers interface IP
        s.connect(('8.8.8.8', 1))
        ip = s.getsockname()[0]
    except Exception:
        ip = '127.0.0.1'
    finally:
        s.close()
    return ip

# --- Static File Serving ---

# Static directories setup
if getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'):
    static_dir = Path(sys._MEIPASS) / "orchestra" / "static"
else:
    static_dir = Path(__file__).resolve().parent / "static"
output_images_dir = settings.output_images_dir

# Create static directories if they don't exist
static_dir.mkdir(parents=True, exist_ok=True)
settings.ensure_dirs()

# --- Background Autonomous Task API ---
@app.get("/api/tasks")
def api_list_tasks():
    """List all active and recent background agentic tasks."""
    from .tools.task_manager import BackgroundTaskManager
    return {"tasks": BackgroundTaskManager.get_instance().list_tasks()}


@app.post("/api/tasks/cancel/{task_id}")
def api_cancel_task(task_id: str):
    """Cancel a running background agentic task."""
    from .tools.task_manager import BackgroundTaskManager
    ok = BackgroundTaskManager.get_instance().cancel_task(task_id)
    return {"success": ok, "task_id": task_id}


# Mount output/images directory to serve generated images
app.mount("/output/images", StaticFiles(directory=str(output_images_dir)), name="images")

# Desktop API status root
@app.get("/")
def serve_home():
    return JSONResponse({
        "status": "online",
        "service": "DARKI Desktop API",
        "agent": "DARKI",
        "version": "2.0.0",
        "mode": "headless_desktop_api"
    })

# Mount static asset directory for desktop client sprite assets
app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")
