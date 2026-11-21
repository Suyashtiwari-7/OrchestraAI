"""
OrchestraAI — Ambient Sensory Perception Engine ("The Eyes and Ears")
=====================================================================
Periodically and unobtrusively monitors active desktop context in the background:
- Watches IDEs (VS Code, Cursor, PyCharm) and Terminals (PowerShell, Windows Terminal) for build/runtime errors.
- Detects compilation failures, unhandled tracebacks, and test crashes unprompted.
- Contextually nudges the user with intelligent JARVIS-level assistance proposals.
- Protects user privacy (skips password managers, banking apps, and incognito sessions).
- Features adaptive sampling, hash deduplication, and a strict 5-minute cooldown to prevent notification fatigue.
"""

import os
import re
import time
import hashlib
import logging
import threading
from typing import Dict, Any, List, Optional, Callable

from ..router import ModelRouter, ClassificationResult
from ..config import TaskType

logger = logging.getLogger("orchestra.assistant.ambient")

# Targeted processes for developer assistance
_DEVELOPER_APPS = frozenset({
    "code.exe", "cursor.exe", "pycharm64.exe", "idea64.exe", "devenv.exe",
    "sublime_text.exe", "notepad++.exe", "windowsterminal.exe", "powershell.exe",
    "cmd.exe", "bash.exe", "mintty.exe", "conhost.exe", "alacritty.exe",
})

# Sensitive application keywords to completely bypass
_SENSITIVE_KEYWORDS = frozenset({
    "password", "1password", "bitwarden", "keepass", "bank", "banking",
    "checkout", "payment", "paypal", "credit card", "authenticator", "keychain",
    "incognito", "inprivate", "private browsing",
})

# Regex patterns indicating compilation or runtime errors
_ERROR_PATTERNS = [
    re.compile(r"Traceback\s+\(most recent call last\):.*?(?:\n[A-Za-z_]+Error:\s*.+)", re.DOTALL),
    re.compile(r"(?:SyntaxError|TypeError|NameError|AttributeError|ImportError|ModuleNotFoundError|KeyError|IndexError|ValueError):\s*.+"),
    re.compile(r"(?:npm ERR!|yarn error|cargo build.*?error|tsc error|error TS\d+:)\s*.+", re.IGNORECASE),
    re.compile(r"(?:Build failed|FAILED \(failures=\d+\)|ERR! code|exit code 1|FATAL ERROR)\b", re.IGNORECASE),
]


class AmbientObserver:
    """Continuous background sensory observer for desktop workspace awareness."""

    POLL_INTERVAL = 30.0         # 30-second sampling cycle
    NUDGE_COOLDOWN = 300.0       # Minimum 5 minutes between proactive ambient nudges
    STUCK_THRESHOLD = 900.0      # 15 minutes on same error state triggers assistance offer

    def __init__(
        self,
        router: Optional[ModelRouter] = None,
        on_nudge: Optional[Callable[[Dict[str, Any]], None]] = None,
        user_name: str = "Suyash",
        db: Optional[Any] = None,
    ):
        self.router = router
        self.on_nudge = on_nudge
        self.user_name = user_name
        self.db = db
        if self.db is None and not os.environ.get("PYTEST_CURRENT_TEST"):
            try:
                from ..memory.database import MemoryDatabase
                self.db = MemoryDatabase()
            except Exception:
                self.db = None

        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()

        self._last_nudge_time: float = 0.0
        self._seen_error_hashes: set[str] = set()
        self._last_active_window: str = ""
        self._window_start_time: float = time.time()
        self._current_error_start_time: Optional[float] = None
        self._last_error_signature: Optional[str] = None

        # Personalization & Habit Engine
        self._process_focus_history: Dict[str, float] = {}  # proc_name: last_focused_time
        self._rejected_suggestions: Dict[str, float] = {}   # target_or_action: rejected_time
        self._protected_apps: set[str] = {"spotify.exe", "music.exe", "discord.exe"}
        self._last_battery_nudge_time: float = 0.0
        self.RECENCY_WINDOW: float = 900.0          # 15 minutes interaction velocity window
        self.REJECTION_COOLDOWN: float = 14400.0    # 4 hours (One-Strike Backoff rule)
        self.BATTERY_NUDGE_COOLDOWN: float = 600.0  # 10 minutes between battery triage nudges

        # Load persisted habit rules from SQLite (survives PC restarts)
        if self.db:
            try:
                persisted_rules = self.db.get_habit_rules()
                for key, rule in persisted_rules.items():
                    pref = rule.get("preference")
                    tgt = rule.get("target")
                    if pref == "rejected":
                        self._rejected_suggestions[key] = time.time()
                        if tgt:
                            self._rejected_suggestions[tgt] = time.time()
                    elif pref == "protected" and tgt:
                        self._protected_apps.add(tgt)
                logger.info(f"[AmbientObserver] Loaded {len(persisted_rules)} persistent habit rules from SQLite.")
            except Exception as e:
                logger.debug(f"[AmbientObserver] Error loading habit rules: {e}")

    def record_user_rejection(self, target_or_key: str):
        """One-Strike Backoff: User rejected a suggestion; suppress it and persist across restarts."""
        clean = (target_or_key or "").strip().lower()
        if clean:
            self._rejected_suggestions[clean] = time.time()
            if self.db:
                try:
                    self.db.save_habit_rule(clean, action="suppress", target=clean, preference="rejected")
                except Exception as e:
                    logger.debug(f"[AmbientObserver] DB save habit rule failed: {e}")
            logger.info(f"[AmbientObserver] One-Strike Backoff recorded for '{clean}'. Persisted to SQLite.")

    def add_protected_app(self, app_name: str):
        """User explicit directive: permanently protect app from resource triage and persist."""
        clean = (app_name or "").strip().lower()
        if clean:
            target_exe = clean if clean.endswith(".exe") else f"{clean}.exe"
            self._protected_apps.add(target_exe)
            if self.db:
                try:
                    self.db.save_habit_rule(f"protect_{clean}", action="protect", target=target_exe, preference="protected")
                except Exception as e:
                    logger.debug(f"[AmbientObserver] DB save protected app failed: {e}")

    def remove_protected_app(self, app_name: str):
        """Remove protection for an application and delete from persistent storage."""
        clean = (app_name or "").strip().lower()
        target_exe = clean if clean.endswith(".exe") else f"{clean}.exe"
        self._protected_apps.discard(target_exe)
        if self.db:
            try:
                self.db.remove_habit_rule(f"protect_{clean}")
            except Exception as e:
                logger.debug(f"[AmbientObserver] DB remove protected app failed: {e}")

    def handle_nudge_response(self, option_value: str) -> Dict[str, Any]:
        """Process user interaction with a proactive suggestion."""
        clean = (option_value or "").strip().lower()
        if "dismiss" in clean or "keep" in clean or "ignore" in clean or "no" in clean:
            target = clean.replace("dismiss_battery_", "").replace("dismiss_", "").strip()
            self.record_user_rejection(target or clean)
            return {"action": "dismissed", "target": target or clean}

        if clean.startswith("close "):
            target = clean[6:].strip()
            from ..tools.system_control import graceful_close_application
            res = graceful_close_application(target)
            return {"action": "closed", "target": target, "result": res}

        return {"action": "unknown", "value": clean}

    def start(self):
        """Start the background ambient observer thread."""
        import os
        if self._running or os.environ.get("PYTEST_CURRENT_TEST"):
            return
        self._running = True
        self._thread = threading.Thread(target=self._observer_loop, daemon=True, name="AmbientObserverThread")
        self._thread.start()
        logger.info("[*] Ambient Sensory Perception Engine ('Eyes and Ears') started.")

    def stop(self):
        """Stop the background ambient observer thread."""
        self._running = False
        if self._thread:
            self._thread.join(timeout=2.0)
            self._thread = None
        logger.info("[*] Ambient Sensory Perception Engine stopped.")

    def _observer_loop(self):
        """Main periodic observation loop."""
        while self._running:
            try:
                self.observe_workspace()
            except Exception as e:
                logger.debug(f"[AmbientObserver] Loop cycle error: {e}")

            time.sleep(self.POLL_INTERVAL)

    def observe_workspace(self) -> Optional[Dict[str, Any]]:
        """Sample the current desktop window and detect actionable contexts."""
        now = time.time()

        # Cooldown guard: do not evaluate if within 5-minute cooldown
        if (now - self._last_nudge_time) < self.NUDGE_COOLDOWN:
            return None

        from ..tools.system_control import get_active_window_details
        win = get_active_window_details()
        if not win.get("success"):
            return None

        title = str(win.get("window_title", "")).strip()
        proc = str(win.get("process_name", "")).strip().lower()

        # 1. Privacy filter
        low_title = title.lower()
        if any(sk in low_title for sk in _SENSITIVE_KEYWORDS) or any(sk in proc for sk in _SENSITIVE_KEYWORDS):
            return None

        # Track window dwelling time and interaction velocity
        if proc:
            self._process_focus_history[proc] = now

        if title != self._last_active_window:
            self._last_active_window = title
            self._window_start_time = now
            self._current_error_start_time = None
            self._last_error_signature = None

        # 2. Inspect active developer workspaces (IDE or Terminal)
        if proc in _DEVELOPER_APPS or any(k in low_title for k in ("visual studio code", "cursor", "powershell", "terminal", "pycharm")):
            nudge = self._inspect_developer_workspace(title, proc, now)
            if nudge:
                return nudge

        # 3. Inspect Battery Triage & Background Vampire Processes (Battery <= 25%)
        battery_nudge = self._inspect_battery_and_resources(title, proc, now)
        if battery_nudge:
            return battery_nudge

        return None

    def _inspect_developer_workspace(self, title: str, proc: str, now: float) -> Optional[Dict[str, Any]]:
        """Inspect terminal/editor context for build failures or tracebacks."""
        # Check clipboard or recent terminal output for error text
        from ..tools.system_control import clipboard_get
        clip_data = clipboard_get()
        clip_text = str(clip_data.get("content", "")) if clip_data.get("success") else ""

        error_match = None
        if clip_text and len(clip_text) < 4000:
            for pat in _ERROR_PATTERNS:
                if m := pat.search(clip_text):
                    error_match = m.group(0).strip()
                    break

        # Also inspect window title for build failure indicators
        if not error_match:
            for pat in _ERROR_PATTERNS:
                if m := pat.search(title):
                    error_match = m.group(0).strip()
                    break

        if not error_match:
            return None

        # Hash error signature
        err_hash = hashlib.sha256(error_match[:200].encode("utf-8")).hexdigest()[:12]
        if err_hash in self._seen_error_hashes:
            return None

        # Error confirmed: mark error start time
        if self._last_error_signature != err_hash:
            self._last_error_signature = err_hash
            self._current_error_start_time = now
            return None  # Give the user a moment (at least 30s) to notice and fix it themselves first!

        # If user has been on this error for at least 30 seconds:
        if self._current_error_start_time and (now - self._current_error_start_time) >= 30.0:
            self._seen_error_hashes.add(err_hash)
            self._last_nudge_time = now

            suggestion, spoken = self._synthesize_proactive_nudge(title, proc, error_match)
            nudge_payload = {
                "sender": "DARKI Ambient Core",
                "title": "Build Error Detected",
                "body": suggestion,
                "spoken_text": spoken,
                "urgency": 8,
                "tier": "VIP",
                "options": [
                    {"label": "Fix this error", "value": f"Fix this build error in {title}: {error_match[:100]}"},
                    {"label": "Ignore", "value": "dismiss"},
                ],
            }

            logger.info(f"[AmbientObserver] Firing proactive assistance nudge: {spoken}")
            if self.on_nudge:
                try:
                    self.on_nudge(nudge_payload)
                except Exception as cb_err:
                    logger.debug(f"[AmbientObserver] on_nudge callback error: {cb_err}")

            return nudge_payload

        return None

    def _synthesize_proactive_nudge(self, title: str, proc: str, error_snippet: str) -> tuple[str, str]:
        """Synthesize a witty, friendly JARVIS-level offer to fix the error."""
        clean_snippet = error_snippet.split("\n")[-1].strip()[:90]
        fallback_text = f"Yo {self.user_name}, noticed `{clean_snippet}` in {title}—want me to analyze and fix that for you?"
        fallback_spoken = f"Yo {self.user_name}, noticed a build error in {title}. Want me to fix that?"

        if not self.router:
            return fallback_text, fallback_spoken

        prompt = (
            f"User '{self.user_name}' is coding in '{title}' ({proc}) and just hit this error:\n"
            f"'''\n{error_snippet[:300]}\n'''\n\n"
            f"Generate a single, natural, sharp 1-sentence proactive JARVIS question proposing to fix it for him. "
            f"Tone: smart, casual, loyal friend (e.g. 'Yo Suyash, noticed that build error in line 42—want me to fix that?'). "
            f"Output ONLY the question, nothing else."
        )
        try:
            clf = ClassificationResult(task_type=TaskType.GENERAL, confidence=1.0, reasoning="Synthesizing ambient proactive suggestion", raw_input=prompt)
            res, _ = self.router.route_text(prompt=prompt, classification=clf, system_prompt="You are DARKI, an ultra-smart autonomous AI assistant.", history=None)
            text = res.content.strip().replace('"', '')
            if text and len(text) < 180:
                return text, text
        except Exception:
            pass

        return fallback_text, fallback_spoken

    def _inspect_battery_and_resources(self, active_title: str, active_proc: str, now: float) -> Optional[Dict[str, Any]]:
        """Evaluate laptop battery level & triage background resource vampires."""
        # Battery nudge cooldown
        if (now - self._last_battery_nudge_time) < self.BATTERY_NUDGE_COOLDOWN:
            return None

        # Build sets of recently active and rejected processes
        recent_procs = {p for p, t in self._process_focus_history.items() if (now - t) < self.RECENCY_WINDOW}
        rejected_keys = {k for k, t in self._rejected_suggestions.items() if (now - t) < self.REJECTION_COOLDOWN}

        from ..tools.system_control import get_battery_triage_analysis
        triage = get_battery_triage_analysis(
            recency_threshold_seconds=self.RECENCY_WINDOW,
            recent_processes=recent_procs,
            protected_processes=self._protected_apps,
        )

        if not triage.get("success") or not triage.get("has_battery") or triage.get("power_plugged"):
            return None

        bat_pct = triage.get("battery_percent", 100)
        # Only intervene if battery is <= 25%
        if bat_pct > 25:
            return None

        mins_left = triage.get("estimated_minutes_left")
        vampires = triage.get("vampires", [])

        # Filter out any vampire that is in rejected_keys
        eligible_vampires = [
            v for v in vampires
            if v["process_name"] not in rejected_keys
            and v["display_name"].lower() not in rejected_keys
            and f"close_{v['process_name']}" not in rejected_keys
        ]

        if not eligible_vampires:
            return None

        top = eligible_vampires[0]
        proc_name = top["process_name"]
        disp_name = top["display_name"]
        mem_mb = top["memory_mb"]
        extra_mins = top["estimated_extra_minutes"]

        # Calculate how long it's been since this vampire was focused (if ever tracked)
        last_focused = self._process_focus_history.get(proc_name)
        idle_desc = f"hasn't been active in {round((now - last_focused) / 60)} minutes" if last_focused else "is idling silently in the background"

        # Synthesize conversational proposal
        active_app_name = "your current work"
        if "visual studio code" in active_title.lower() or active_proc == "code.exe":
            active_app_name = "VS Code"
        elif "terminal" in active_title.lower() or active_proc in ("powershell.exe", "cmd.exe", "windowsterminal.exe"):
            active_app_name = "your terminal"
        elif active_title:
            active_app_name = f"'{active_title[:28]}'"

        body_text = (
            f"Hey {self.user_name}, your laptop battery is down to {bat_pct}%"
            + (f" (~{int(mins_left)}m left)" if mins_left else "")
            + f". I noticed {disp_name} {idle_desc} ({int(mem_mb)}MB RAM). "
            f"Want me to gracefully close it so you get ~{extra_mins} more minutes in {active_app_name}?"
        )
        spoken_text = (
            f"Hey {self.user_name}, battery is at {bat_pct} percent. "
            f"Want me to close idle {disp_name} to save about {extra_mins} minutes of battery?"
        )

        self._last_battery_nudge_time = now
        self._last_nudge_time = now

        nudge_payload = {
            "sender": "DARKI Resource Triage",
            "title": f"Battery Triage ({bat_pct}%)",
            "body": body_text,
            "spoken_text": spoken_text,
            "urgency": 9 if bat_pct <= 10 else 7,
            "tier": "VIP",
            "process_target": proc_name,
            "options": [
                {"label": f"Close {disp_name} (+{extra_mins}m)", "value": f"close {proc_name}"},
                {"label": "Keep it open", "value": f"dismiss_battery_{proc_name}"},
            ],
        }

        logger.info(f"[AmbientObserver] Firing battery triage suggestion: {body_text}")
        if self.on_nudge:
            try:
                self.on_nudge(nudge_payload)
            except Exception as cb_err:
                logger.debug(f"[AmbientObserver] on_nudge callback error: {cb_err}")

        return nudge_payload

