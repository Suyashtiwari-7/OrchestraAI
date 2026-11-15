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
    ):
        self.router = router
        self.on_nudge = on_nudge
        self.user_name = user_name

        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()

        self._last_nudge_time: float = 0.0
        self._seen_error_hashes: set[str] = set()
        self._last_active_window: str = ""
        self._window_start_time: float = time.time()
        self._current_error_start_time: Optional[float] = None
        self._last_error_signature: Optional[str] = None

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

        # Track window dwelling time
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
