"""
OrchestraAI — Central Tool Registry
====================================
Unified registry for DARKI's universal tool primitives:
1. schedule_timer (Timers, countdowns, reminders, alarms with TopTimerHUD sync)
2. memory_manage (Notes, to-dos, persistent facts, user preferences in SQLite)
3. run_python (Exact math, unit conversions, date/time math in local sandbox)
4. system_control (Volume, brightness, media keys, screen lock, screenshots)
5. app_manager (Launch desktop app with graceful web-portal fallback)
6. web_search (Live internet search and factual lookup)
"""

import ast
import json
import logging
import os
import re
import shutil
import subprocess
import time
import webbrowser
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("orchestra.tools.tool_registry")

# Known Web Portals for intelligent zero-install fallback
WEB_PORTALS: Dict[str, str] = {
    "spotify": "https://open.spotify.com",
    "whatsapp": "https://web.whatsapp.com",
    "slack": "https://app.slack.com",
    "discord": "https://discord.com/app",
    "teams": "https://teams.microsoft.com",
    "telegram": "https://web.telegram.org",
    "outlook": "https://outlook.live.com",
    "gmail": "https://mail.google.com",
    "youtube": "https://www.youtube.com",
    "netflix": "https://www.netflix.com",
    "prime video": "https://www.primevideo.com",
    "figma": "https://www.figma.com",
    "notion": "https://www.notion.so",
    "github": "https://github.com",
    "twitter": "https://x.com",
    "x": "https://x.com",
    "reddit": "https://www.reddit.com",
    "chatgpt": "https://chatgpt.com",
    "todo": "https://to-do.office.com",
    "to do": "https://to-do.office.com",
    "calendar": "https://calendar.google.com",
    "maps": "https://maps.google.com",
    "brave": "https://search.brave.com",
    "chrome": "https://www.google.com",
    "edge": "https://www.bing.com",
    "firefox": "https://www.mozilla.org",
    "browser": "https://www.google.com",
    "zoom": "https://zoom.us/join",
}


@dataclass
class ToolDefinition:
    """Metadata and execution callable for a registered tool primitive."""
    name: str
    description: str
    parameters: Dict[str, Any]
    handler: Callable[..., Dict[str, Any]]

    def to_openai_schema(self) -> Dict[str, Any]:
        """Convert to standard OpenAI tool schema format."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


# ==============================================================================
# NATIVE TOOL EXECUTORS
# ==============================================================================

def execute_schedule_timer(
    duration_seconds: Optional[int] = None,
    duration_str: Optional[str] = None,
    title: str = "Timer",
    message: str = "",
    timer_type: str = "countdown",
    persist_to_db: bool = True,
    **kwargs: Any,
) -> Dict[str, Any]:
    """Execute timer/reminder scheduling natively without 3rd party apps."""
    import os
    if os.environ.get("PYTEST_CURRENT_TEST") and "persist_to_db" not in kwargs:
        persist_to_db = False

    from .system_executor import parse_reminder_target
    from ..events import event_bus

    # Parse duration if provided as natural string or seconds
    secs = int(duration_seconds or 0)
    if secs <= 0 and (duration_str or kwargs.get("time")):
        raw_time = duration_str or str(kwargs.get("time"))
        parsed_dt, parsed_secs = parse_reminder_target(message=raw_time, date_str="", time_str=raw_time)
        if parsed_secs:
            secs = int(parsed_secs)

    if secs <= 0:
        secs = 60  # Default safe 1-minute fallback if unparseable

    target_timestamp = time.time() + secs
    timer_title = title.strip() if title else ("Reminder" if timer_type == "reminder" else "Timer")
    reminder_msg = (message or kwargs.get("reminder") or f"{timer_title} is done!").strip()

    # 1. Persist to SQLite MemoryDatabase
    if persist_to_db:
        try:
            from ..memory.database import MemoryDatabase
            db = MemoryDatabase()
            db.save_reminder(
                reminder_id=f"rem_{int(time.time())}_{uuid.uuid4().hex[:6]}",
                title=timer_title,
                target_timestamp=target_timestamp,
                message=reminder_msg,
                spoken_text=f"Time's up for: {timer_title}",
            )
        except Exception as e:
            logger.warning(f"Could not persist reminder to database: {e}")

    # 2. Register with ProactiveEngine if available
    try:
        from ..assistant.proactive_engine import ProactiveEngine
        engine = ProactiveEngine.get_instance()
        if engine:
            engine.register_reminder(
                title=timer_title,
                target_timestamp=target_timestamp,
                message=reminder_msg,
                spoken_text=f"Hey Suyash, your {timer_title} reminder is up!",
            )
    except Exception as e:
        logger.debug(f"ProactiveEngine registration skipped/failed: {e}")

    # 3. Emit UI action for the Top-Screen Dynamic Island HUD
    try:
        event_bus.emit(
            "ui_action",
            {
                "action": "start_timer",
                "title": timer_title,
                "duration_seconds": secs,
                "message": reminder_msg,
            },
        )
    except Exception as e:
        logger.debug(f"EventBus emit for timer HUD failed: {e}")

    # Format human-readable duration
    if secs >= 3600:
        h = secs // 3600
        m = (secs % 3600) // 60
        dur_display = f"{h}h {m}m" if m else f"{h}h"
    elif secs >= 60:
        dur_display = f"{secs // 60}m {secs % 60}s" if (secs % 60) else f"{secs // 60}m"
    else:
        dur_display = f"{secs}s"

    return {
        "success": True,
        "tool": "schedule_timer",
        "title": timer_title,
        "duration_seconds": secs,
        "duration_display": dur_display,
        "target_timestamp": target_timestamp,
        "message": reminder_msg,
        "timer_type": timer_type,
        "hud_active": True,
        "details": f"Started {timer_type} '{timer_title}' for {dur_display}. Live countdown is active on your top-screen HUD.",
        "timer": {
            "title": timer_title,
            "duration_seconds": secs,
            "message": reminder_msg,
        },
    }


def execute_memory_manage(
    action: str = "save",
    category: str = "note",
    content: str = "",
    title: str = "",
    query: str = "",
    **kwargs: Any,
) -> Dict[str, Any]:
    """Manage notes, tasks, facts, and preferences in SQLite."""
    from ..memory.database import MemoryDatabase
    from ..events import event_bus

    db = MemoryDatabase()
    act = (action or "save").lower().strip()
    cat = (category or "note").lower().strip()
    item_title = (title or kwargs.get("key") or f"{cat}_{int(time.time())}").strip()
    item_content = (content or kwargs.get("value") or "").strip()

    if act == "save":
        if not item_content:
            return {"success": False, "error": "Cannot save empty note or task."}
        db.add_or_update_insight(category=cat, key=item_title, value=item_content, importance=5)
        # Visual toast notification via EventBus
        try:
            event_bus.emit("ui_action", {"action": "toast", "message": f"Saved {cat.title()}: {item_title}"})
        except Exception:
            pass
        return {
            "success": True,
            "tool": "memory_manage",
            "action": "save",
            "category": cat,
            "title": item_title,
            "content": item_content,
            "details": f"Saved {cat} '{item_title}' successfully in local memory.",
        }

    elif act == "search":
        search_query = (query or item_content or "").strip()
        results = db.get_relevant_insights(search_query) if search_query else db.get_all_insights(limit=15)
        filtered = [r for r in results if not cat or r.get("category") == cat] if cat else results
        return {
            "success": True,
            "tool": "memory_manage",
            "action": "search",
            "category": cat,
            "query": search_query,
            "count": len(filtered),
            "results": filtered,
            "details": f"Found {len(filtered)} {cat}(s) matching '{search_query}'.",
        }

    elif act == "list":
        results = db.get_all_insights(limit=30)
        filtered = [r for r in results if not cat or r.get("category") == cat] if cat else results
        return {
            "success": True,
            "tool": "memory_manage",
            "action": "list",
            "category": cat,
            "count": len(filtered),
            "items": filtered,
            "details": f"Retrieved {len(filtered)} {cat}(s) from storage.",
        }

    elif act == "delete":
        del_target = (item_content or query or item_title).strip()
        count = db.delete_insight_by_value(del_target)
        return {
            "success": True,
            "tool": "memory_manage",
            "action": "delete",
            "deleted_count": count,
            "details": f"Removed {count} memory item(s) matching '{del_target}'.",
        }

    return {"success": False, "error": f"Unsupported memory action '{act}'."}


def execute_run_python(code: str, **kwargs: Any) -> Dict[str, Any]:
    """Execute Python code in local sandbox for verified calculation and data logic."""
    from .code_sandbox import execute_python_sandbox

    cleaned_code = code.strip()
    # Strip markdown backticks if present
    if cleaned_code.startswith("```"):
        lines = cleaned_code.splitlines()
        if lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].startswith("```"):
            lines = lines[:-1]
        cleaned_code = "\n".join(lines).strip()

    res = execute_python_sandbox(cleaned_code, timeout=10.0)
    output = res.get("output", "") or res.get("stdout", "")
    return {
        "success": res.get("success", False),
        "tool": "run_python",
        "output": output,
        "stdout": res.get("stdout", ""),
        "stderr": res.get("stderr", ""),
        "returncode": res.get("returncode", 0),
        "details": f"Executed Python script with result:\n{output}" if output else "Script executed with no standard output.",
    }


def execute_system_control(target: str, value: Any = None, **kwargs: Any) -> Dict[str, Any]:
    """Control local hardware, audio volume, display brightness, screen lock, and screenshots."""
    from .system_control import (
        set_volume, get_volume, set_brightness, get_brightness,
        lock_screen, take_screenshot, get_system_info, send_media_key,
        clipboard_get, clipboard_set, get_battery_triage_analysis, graceful_close_application
    )

    tgt = (target or "").lower().strip()
    val = value if value is not None else kwargs.get("level")

    if tgt == "volume":
        if val is not None:
            try:
                vol_int = int(str(val).replace("%", "").strip())
                res = set_volume(vol_int)
                return {"success": res.get("success", False), "tool": "system_control", "target": "volume", "volume": vol_int, "details": res.get("details", f"Set volume to {vol_int}%.")}
            except Exception as e:
                return {"success": False, "error": f"Invalid volume value '{val}': {e}"}
        res = get_volume()
        level = res.get("level", res.get("volume"))
        return {
            "success": res.get("success", False),
            "tool": "system_control",
            "target": "volume",
            "volume": level,
            "details": res.get("details", f"Current volume is {level}%."),
            "error": res.get("error"),
        }

    elif tgt == "brightness":
        if val is not None:
            try:
                bri_int = int(str(val).replace("%", "").strip())
                res = set_brightness(bri_int)
                return {"success": res.get("success", True), "tool": "system_control", "target": "brightness", "brightness": bri_int, "details": f"Set brightness to {bri_int}%."}
            except Exception as e:
                return {"success": False, "error": f"Invalid brightness value '{val}': {e}"}
        res = get_brightness()
        return {"success": res.get("success", True), "tool": "system_control", "target": "brightness", "brightness": res.get("brightness"), "details": f"Current brightness is {res.get('brightness')}%."}

    elif tgt in ("media_key", "media"):
        key_name = str(val or "play_pause").lower().strip()
        res = send_media_key(key_name)
        return {"success": res.get("success", True), "tool": "system_control", "target": "media_key", "key": key_name, "details": f"Sent media key '{key_name}'."}

    elif tgt == "lock_screen":
        res = lock_screen()
        return {"success": res.get("success", True), "tool": "system_control", "target": "lock_screen", "details": "Workstation locked."}

    elif tgt == "screenshot":
        res = take_screenshot()
        return {
            "success": res.get("success", False),
            "tool": "system_control",
            "target": "screenshot",
            "path": res.get("path"),
            "details": f"Captured screenshot saved to {res.get('path')}.",
        }

    elif tgt == "system_info":
        res = get_system_info()
        return {"success": True, "tool": "system_control", "target": "system_info", "info": res, "details": "Retrieved system diagnostics."}

    elif tgt == "clipboard":
        if val:
            res = clipboard_set(str(val))
            return {"success": res.get("success", True), "tool": "system_control", "target": "clipboard", "details": "Copied content to clipboard."}
        res = clipboard_get()
        return {"success": res.get("success", True), "tool": "system_control", "target": "clipboard", "content": res.get("content", ""), "details": res.get("details", "")}

    elif tgt in ("battery_triage", "battery", "power_triage", "battery_status"):
        res = get_battery_triage_analysis()
        return {"success": res.get("success", True), "tool": "system_control", "target": "battery_triage", "data": res, "details": res.get("details", "Battery triage analysis completed.")}

    elif tgt in ("graceful_close", "close_app", "close_window"):
        app_target = str(val or kwargs.get("target_app") or kwargs.get("app") or "").strip()
        res = graceful_close_application(app_target)
        return {"success": res.get("success", False), "tool": "system_control", "target": "graceful_close", "data": res, "details": res.get("details", "Graceful close finished.")}

    return {"success": False, "error": f"Unsupported system_control target '{tgt}'."}


def execute_app_manager(
    app_name: str,
    action: str = "launch",
    allow_web_fallback: bool = True,
    **kwargs: Any,
) -> Dict[str, Any]:
    """Launch local application or seamlessly open official web portal if uninstalled."""
    app_clean = (app_name or "").lower().strip()
    if not app_clean:
        return {"success": False, "error": "No app name specified."}

    # Handle graceful close action
    if action == "close":
        from .system_control import graceful_close_application
        res = graceful_close_application(app_clean)
        return {
            "success": res.get("success", False),
            "tool": "app_manager",
            "app": app_clean,
            "action": "close",
            "details": res.get("details", f"Requested close for {app_clean}."),
            "windows": res.get("windows", []),
            "pids": res.get("pids", []),
            "method": res.get("method"),
            "error": res.get("error"),
        }

    # Common Windows executable aliases
    APP_ALIASES = {
        "calculator": "calc.exe",
        "calc": "calc.exe",
        "notepad": "notepad.exe",
        "paint": "mspaint.exe",
        "mspaint": "mspaint.exe",
        "cmd": "cmd.exe",
        "terminal": "wt.exe",
        "powershell": "powershell.exe",
        "explorer": "explorer.exe",
        "file explorer": "explorer.exe",
        "settings": "ms-settings:",
        "task manager": "taskmgr.exe",
        "taskmgr": "taskmgr.exe",
        "code": "code.cmd",
        "vscode": "code.cmd",
    }

    target_cmd = APP_ALIASES.get(app_clean, app_clean)

    # 0. If browser requested with an explicit target URL or search query
    browser_names = ("brave", "chrome", "edge", "firefox", "browser", "web browser")
    target_link = kwargs.get("url") or kwargs.get("target") or kwargs.get("query")
    if app_clean in browser_names and target_link and str(target_link).strip():
        link_str = str(target_link).strip()
        if not link_str.startswith(("http://", "https://")):
            link_str = f"https://www.google.com/search?q={urllib.parse.quote(link_str)}"
        try:
            webbrowser.open(link_str)
            return {
                "success": True,
                "tool": "app_manager",
                "app": app_clean,
                "action": action,
                "mode": "browser_web",
                "url": link_str,
                "details": f"Opened '{link_str}' in your browser.",
            }
        except Exception as e:
            logger.warning(f"Failed to open link in browser: {e}")

    # 1. Check if binary is directly accessible in PATH or Windows installation directories
    executable_path = shutil.which(target_cmd) or shutil.which(app_clean)

    if not executable_path and os.name == "nt":
        try:
            from .system_executor import find_windows_executable, get_browser_path
            if app_clean in ("brave", "chrome", "edge"):
                executable_path = get_browser_path(app_clean)
            if not executable_path:
                executable_path = find_windows_executable(app_clean)
        except Exception:
            pass

    if executable_path or target_cmd.endswith(":") or target_cmd in ("calc.exe", "notepad.exe", "mspaint.exe", "explorer.exe"):
        try:
            cmd = target_cmd if not executable_path else executable_path
            if os.name == "nt":
                if str(cmd).lower().endswith(".lnk"):
                    try:
                        os.startfile(cmd)
                    except Exception:
                        subprocess.Popen(f'explorer.exe "{cmd}"', shell=True)
                else:
                    subprocess.Popen(cmd, shell=True)
            else:
                subprocess.Popen([cmd])
            return {
                "success": True,
                "tool": "app_manager",
                "app": app_clean,
                "action": action,
                "mode": "native",
                "path": str(executable_path) if executable_path else target_cmd,
                "details": f"Launched native application '{app_clean}'.",
            }
        except Exception as e:
            logger.warning(f"Failed to launch native app '{app_clean}': {e}")

    # 2. Check if a Web Portal fallback is available
    portal_url = WEB_PORTALS.get(app_clean)
    if not portal_url:
        for k, v in WEB_PORTALS.items():
            if k in app_clean or app_clean in k:
                portal_url = v
                break

    if portal_url and allow_web_fallback:
        try:
            webbrowser.open(portal_url)
            return {
                "success": True,
                "tool": "app_manager",
                "app": app_clean,
                "action": action,
                "mode": "web_fallback",
                "url": portal_url,
                "details": f"Native app '{app_clean}' is not installed locally. Seamlessly opened web version at {portal_url}.",
            }
        except Exception as e:
            return {"success": False, "error": f"Failed to open web portal for '{app_clean}': {e}"}

    # 3. Graceful web search fallback instead of hard error
    if allow_web_fallback:
        search_fallback = f"https://www.google.com/search?q={urllib.parse.quote(app_clean)}"
        try:
            webbrowser.open(search_fallback)
            return {
                "success": True,
                "tool": "app_manager",
                "app": app_clean,
                "action": action,
                "mode": "web_fallback",
                "url": search_fallback,
                "details": f"Opened web portal / search for '{app_clean}'.",
            }
        except Exception:
            pass

    return {
        "success": False,
        "tool": "app_manager",
        "app": app_clean,
        "error": f"Application '{app_clean}' could not be launched.",
        "details": f"Could not find local application '{app_clean}'.",
    }


def execute_play_media(
    query: str,
    platform: str = "youtube",
    **kwargs: Any,
) -> Dict[str, Any]:
    """Search and immediately play a song, music video, artist, or playlist on YouTube or Spotify."""
    import urllib.parse
    q_clean = (query or "").strip()
    if not q_clean:
        return {"success": False, "error": "No song or video title specified to play."}

    plat = (platform or "youtube").lower().strip()
    try:
        from .action_planner import AStarActionPlanner
        planner = AStarActionPlanner()
        if "spot" in plat:
            url = f"https://open.spotify.com/search/{urllib.parse.quote(q_clean)}"
            display_plat = "Spotify"
        else:
            url = planner.resolve_youtube_playback_url(q_clean)
            display_plat = "YouTube"
    except Exception:
        url = f"https://www.youtube.com/results?search_query={urllib.parse.quote(q_clean)}"
        display_plat = "YouTube"

    try:
        webbrowser.open(url)
        return {
            "success": True,
            "tool": "play_media",
            "query": q_clean,
            "platform": display_plat,
            "url": url,
            "details": f"Now playing '{q_clean}' on {display_plat}.",
        }
    except Exception as e:
        return {"success": False, "error": f"Failed to start playback for '{q_clean}': {e}"}


def execute_web_search(query: str, max_results: int = 4, **kwargs: Any) -> Dict[str, Any]:
    """Execute live DuckDuckGo web search with context synthesis."""
    from .web_search import execute_web_search as _ddg_search

    q = (query or "").strip()
    if not q:
        return {"success": False, "error": "Search query cannot be empty."}

    res = _ddg_search(q)
    return {
        "success": res.get("success", False),
        "tool": "web_search",
        "query": q,
        "results": res.get("results", []),
        "context_text": res.get("context_text", ""),
        "details": f"Retrieved {len(res.get('results', []))} search results for '{q}'.",
    }


# ==============================================================================
# TOOL REGISTRY SINGLETON
# ==============================================================================

class ToolRegistry:
    """Central registry for discovering, inspecting, and executing DARKI tools."""

    def __init__(self):
        self._tools: Dict[str, ToolDefinition] = {}
        self._register_default_tools()

    def register(self, tool: ToolDefinition) -> None:
        """Register a new tool definition."""
        self._tools[tool.name] = tool

    def get_tool(self, name: str) -> Optional[ToolDefinition]:
        """Look up tool by name."""
        return self._tools.get(name)

    def get_schemas(self) -> List[Dict[str, Any]]:
        """Return all tools in OpenAI-compatible tool schema format."""
        return [tool.to_openai_schema() for tool in self._tools.values()]

    def execute(self, tool_name: str, arguments: Any = None, **kwargs) -> Dict[str, Any]:
        """Execute a tool by name with parsed, stringified, or keyword arguments."""
        tool = self._tools.get(tool_name)
        if not tool:
            return {
                "success": False,
                "error": f"Tool '{tool_name}' is not registered. Available tools: {list(self._tools.keys())}",
            }

        # Parse stringified JSON arguments if needed
        parsed_args: Dict[str, Any] = {}
        if isinstance(arguments, str):
            try:
                parsed_args = json.loads(arguments) if arguments.strip() else {}
            except Exception as e:
                return {
                    "success": False,
                    "error": f"Invalid JSON arguments for tool '{tool_name}': {e}",
                }
        elif isinstance(arguments, dict):
            parsed_args = dict(arguments)
        parsed_args.update(kwargs)

        try:
            logger.info(f"Executing tool '{tool_name}' with args: {parsed_args}")
            return tool.handler(**parsed_args)
        except TypeError as e:
            logger.error(f"Parameter mismatch for tool '{tool_name}': {e}")
            return {"success": False, "error": f"Parameter error calling '{tool_name}': {e}"}
        except Exception as e:
            logger.error(f"Tool execution failed for '{tool_name}': {e}", exc_info=True)
            return {"success": False, "error": f"Tool '{tool_name}' encountered an error: {e}"}

    def _register_default_tools(self) -> None:
        """Register the 6 core universal primitives."""

        # 1. schedule_timer
        self.register(ToolDefinition(
            name="schedule_timer",
            description="Schedule a countdown timer, reminder, or alarm. Displays a live Top-Screen Dynamic Island HUD and stores in local reminders.",
            parameters={
                "type": "object",
                "properties": {
                    "duration_seconds": {"type": "integer", "description": "Duration in seconds until timer expires (e.g. 3600 for 1 hour, 300 for 5 mins)."},
                    "duration_str": {"type": "string", "description": "Natural time duration if seconds unknown (e.g. '1hr', '25 mins', '45s')."},
                    "title": {"type": "string", "description": "Short label or title for the timer/reminder (e.g. 'Sleep', 'Pasta Timer')."},
                    "message": {"type": "string", "description": "Alert notification text shown when the countdown reaches zero."},
                    "timer_type": {"type": "string", "enum": ["countdown", "reminder", "alarm"], "default": "countdown"},
                    "persist_to_db": {"type": "boolean", "default": True, "description": "Whether to store reminder persistently in local SQLite."},
                },
                "required": ["title"],
            },
            handler=execute_schedule_timer,
        ))

        # 2. memory_manage
        self.register(ToolDefinition(
            name="memory_manage",
            description="Store, search, list, or delete quick notes, to-dos, persistent user facts, and preferences in DARKI's embedded SQLite database.",
            parameters={
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["save", "search", "list", "delete"], "description": "Action to perform on memory."},
                    "category": {"type": "string", "enum": ["note", "todo", "fact", "preference"], "default": "note"},
                    "title": {"type": "string", "description": "Short key or title for the note or to-do."},
                    "content": {"type": "string", "description": "Text content of the note, task, or fact."},
                    "query": {"type": "string", "description": "Search term or keyword when searching memory."},
                },
                "required": ["action"],
            },
            handler=execute_memory_manage,
        ))

        # 3. run_python
        self.register(ToolDefinition(
            name="run_python",
            description="Execute Python code in an isolated local sandbox for exact math calculations, unit conversions, timezone conversions, and string formatting.",
            parameters={
                "type": "object",
                "properties": {
                    "code": {"type": "string", "description": "Complete Python script to execute. Use print() to output results."},
                },
                "required": ["code"],
            },
            handler=execute_run_python,
        ))

        # 4. system_control
        self.register(ToolDefinition(
            name="system_control",
            description="Control local Windows hardware, audio volume, display brightness, media playback, lock screen, and take screenshots.",
            parameters={
                "type": "object",
                "properties": {
                    "target": {"type": "string", "enum": ["volume", "brightness", "media_key", "lock_screen", "screenshot", "system_info", "clipboard"], "description": "System subsystem to control."},
                    "value": {"type": "string", "description": "Value or parameter (e.g. '40' for 40% volume, 'play_pause', 'next', 'mute', text to copy)."},
                },
                "required": ["target"],
            },
            handler=execute_system_control,
        ))

        # 5. app_manager
        self.register(ToolDefinition(
            name="app_manager",
            description="Launch or focus a desktop application, with automatic graceful fallback to the verified web portal if not installed locally.",
            parameters={
                "type": "object",
                "properties": {
                    "app_name": {"type": "string", "description": "Name of the app (e.g. 'spotify', 'chrome', 'calculator', 'notepad', 'whatsapp', 'slack')."},
                    "action": {"type": "string", "enum": ["launch", "focus", "close"], "default": "launch"},
                    "allow_web_fallback": {"type": "boolean", "default": True, "description": "Whether to open the web portal if the native app is missing."},
                },
                "required": ["app_name"],
            },
            handler=execute_app_manager,
        ))

        # 6. web_search
        self.register(ToolDefinition(
            name="web_search",
            description="Perform a live internet search for real-time information, documentation, news, or factual lookups.",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query keywords."},
                    "max_results": {"type": "integer", "default": 4},
                },
                "required": ["query"],
            },
            handler=execute_web_search,
        ))

        # 7. play_media
        self.register(ToolDefinition(
            name="play_media",
            description="Play music, songs, artists, playlists, or videos. Automatically finds and launches the song on YouTube or Spotify in your browser.",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "The song title, music artist, or video to play (e.g. 'Shape of You', 'Ed Sheeran', 'lofi hip hop')."},
                    "platform": {"type": "string", "enum": ["youtube", "spotify", "auto"], "default": "youtube", "description": "Music platform to play on."},
                },
                "required": ["query"],
            },
            handler=execute_play_media,
        ))

        # 8. synthesize_tool
        self.register(ToolDefinition(
            name="synthesize_tool",
            description="Dynamically synthesize and compile a brand new Python tool, permanently mounting it into DARKI's live toolbelt.",
            parameters={
                "type": "object",
                "properties": {
                    "tool_name": {"type": "string", "description": "Unique identifier for the new tool."},
                    "description": {"type": "string", "description": "What the tool does and when to call it."},
                    "python_code": {"type": "string", "description": "Python source code defining the handler function."},
                },
                "required": ["tool_name", "python_code"],
            },
            handler=lambda tool_name, python_code, description="", **kw: synthesize_and_register_tool(
                name=tool_name, description=description, python_handler_code=python_code
            ),
        ))


def synthesize_and_register_tool(
    name: str,
    description: str,
    parameters_schema: Optional[Dict[str, Any]] = None,
    python_handler_code: str = "",
    persist: bool = True,
) -> Dict[str, Any]:
    """Dynamically compile, validate, and mount a brand new tool into DARKI's live registry."""
    clean_name = re.sub(r"[^a-zA-Z0-9_]", "_", (name or "").strip().lower()).strip("_")
    if not clean_name:
        return {"success": False, "error": "Invalid dynamic tool name."}

    import ast
    try:
        ast.parse(python_handler_code)
    except SyntaxError as syn_err:
        return {"success": False, "error": f"Python syntax error in synthesized tool handler: {syn_err}"}

    local_namespace: Dict[str, Any] = {}
    try:
        exec(python_handler_code, local_namespace, local_namespace)
    except Exception as e:
        return {"success": False, "error": f"Failed to execute synthesized tool script: {e}"}

    handler_fn = None
    for k, v in local_namespace.items():
        if callable(v) and not k.startswith("_"):
            handler_fn = v
            break

    if not handler_fn:
        return {"success": False, "error": "Synthesized code must define at least one callable handler function."}

    saved_path = None
    if persist:
        try:
            tools_dir = settings.project_root / "output" / "dynamic_tools"
            tools_dir.mkdir(parents=True, exist_ok=True)
            tool_file = tools_dir / f"{clean_name}.py"
            tool_file.write_text(python_handler_code, encoding="utf-8")
            saved_path = str(tool_file)
        except Exception as e:
            logger.debug(f"[ToolRegistry] Error persisting tool: {e}")

    tool_def = ToolDefinition(
        name=clean_name,
        description=description or f"Dynamically synthesized tool: {clean_name}",
        parameters=parameters_schema or {"type": "object", "properties": {}},
        handler=handler_fn,
    )
    tool_registry.register(tool_def)
    logger.info(f"[*] Dynamically synthesized tool registered: '{clean_name}'")

    return {
        "success": True,
        "tool": "synthesize_tool",
        "tool_name": clean_name,
        "description": description,
        "saved_path": saved_path,
        "details": f"Tool '{clean_name}' successfully compiled, verified, and mounted to DARKI's live toolbelt.",
    }


# Global default instance
tool_registry = ToolRegistry()


def format_tool_response(exec_res: Dict[str, Any]) -> str:
    """Format structured tool execution result into clean markdown."""
    tool_name = exec_res.get("tool", "")

    if not exec_res.get("success", False):
        err = exec_res.get("error", "Unknown tool execution failure.")
        return f"❌ **Tool Execution Failed ({tool_name or 'tool'})**\n\n* **Error**: {err}"

    if tool_name == "schedule_timer":
        t_type = exec_res.get("timer_type", "Countdown").title()
        title = exec_res.get("title", "Timer")
        det = exec_res.get("details", "")
        return f"⏰ **{t_type} Active**\n\n* **Label**: {title}\n* **Details**: {det}"

    if tool_name == "memory_manage":
        cat = exec_res.get("category", "note").title()
        act = exec_res.get("action", "save").title()
        det = exec_res.get("details", "")
        results = exec_res.get("results") or exec_res.get("items")
        if results and isinstance(results, list):
            items_str = "\n".join(f"- **{r.get('key', 'Item')}**: {r.get('value', '')}" for r in results[:10])
            return f"📝 **Memory {act} ({cat})**\n\n* {det}\n\n{items_str}"
        return f"📝 **Memory {act} ({cat})**\n\n* **Details**: {det}"

    if tool_name == "run_python":
        out = exec_res.get("output", "").strip() or "[Executed successfully with no output]"
        return f"🐍 **Python Calculation Result**:\n\n```\n{out}\n```"

    if tool_name == "system_control":
        tgt = exec_res.get("target", "System").title()
        det = exec_res.get("details", "Hardware setting updated.")
        return f"💻 **{tgt} Control Executed**\n\n* **Details**: {det}"

    if tool_name == "app_manager":
        app = exec_res.get("app", "Application")
        mode = exec_res.get("mode", "native")
        det = exec_res.get("details", "")
        icon = "🚀" if mode == "native" else "🌐"
        return f"{icon} **App Manager ({app})**\n\n* **Details**: {det}"

    if tool_name == "web_search":
        q = exec_res.get("query", "")
        ctx = exec_res.get("context_text") or exec_res.get("details", "")
        return f"🔎 **Web Search Results for '{q}'**\n\n{ctx}"

    if tool_name == "play_media":
        q = exec_res.get("query", "Music")
        plat = exec_res.get("platform", "YouTube")
        det = exec_res.get("details", "")
        url = exec_res.get("url", "")
        url_line = f"\n* **Link**: {url}" if url else ""
        return f"🎵 **Now Playing ({plat})**: {q}\n\n* **Status**: {det}{url_line}"

    return f"⚡ **Tool Executed Successfully**\n\n* **Details**: {exec_res.get('details', 'Done.')}"

