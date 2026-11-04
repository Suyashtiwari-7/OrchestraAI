"""
OrchestraAI — Custom API Keys & Alert Rate-Limiter Manager
==========================================================
Enables custom API key inputs with real-time provider auto-detection,
multi-key prioritization, and rate-limited notification handling (max 4/day).
"""

import json
import logging
import os
import re
import time
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("orchestra.api_keys_manager")

# Alert rate-limiting constants
MAX_ALERTS_PER_DAY = 4
MIN_ALERT_INTERVAL_SECONDS = 7200  # 2 hours between repeated alerts for same provider


def detect_provider(key: str) -> Dict[str, str]:
    """
    Auto-detect the LLM provider based on API key prefix and pattern.
    Supports Google Gemini, Groq, NVIDIA NIM, Anthropic Claude, OpenAI, and Ollama.
    """
    k = (key or "").strip()
    if not k:
        return {"provider": "unknown", "display_name": "Enter API key...", "icon": "🔑"}

    # Google Gemini: AIzaSy..., AIza..., AQ...., ya29....
    if k.startswith(("AIzaSy", "AIza", "AQ.", "ya29.")):
        return {"provider": "gemini", "display_name": "Google Gemini", "icon": "✨"}

    # Groq: gsk_...
    if k.startswith("gsk_"):
        return {"provider": "groq", "display_name": "Groq", "icon": "⚡"}

    # NVIDIA NIM: nvapi-...
    if k.startswith("nvapi-"):
        return {"provider": "nvidia_nim", "display_name": "NVIDIA NIM", "icon": "🟢"}

    # Anthropic Claude: sk-ant-...
    if k.startswith("sk-ant-"):
        return {"provider": "claude", "display_name": "Anthropic Claude", "icon": "🟣"}

    # OpenRouter: sk-or-...
    if k.startswith("sk-or-"):
        return {"provider": "openrouter", "display_name": "OpenRouter", "icon": "🌐"}

    # OpenAI / DeepSeek: sk-proj-..., sk-...
    if k.startswith("sk-proj-") or (k.startswith("sk-") and len(k) >= 20):
        return {"provider": "openai", "display_name": "OpenAI / Compatible", "icon": "🧠"}

    # Local Ollama / custom endpoint
    if k.startswith(("http://", "https://")) or ":11434" in k:
        return {"provider": "ollama", "display_name": "Ollama (Local)", "icon": "🦙"}

    return {"provider": "custom", "display_name": "Custom Key", "icon": "🔑"}


def mask_api_key(key: Optional[str]) -> str:
    """Mask an API key for safe UI display (e.g. gsk_••••••••••••eLK6)."""
    if not key or len(key) < 8:
        return ""
    prefix = key[:4]
    suffix = key[-4:]
    return f"{prefix}••••••••••••{suffix}"


@dataclass
class CustomKeyEntry:
    id: str
    key: str
    provider: str
    priority: int
    display_name: str = ""
    icon: str = "🔑"
    is_active: bool = True
    last_error: Optional[str] = None
    last_error_time: Optional[float] = None

    def to_dict(self, masked: bool = False) -> Dict[str, Any]:
        d = asdict(self)
        if masked:
            d["key"] = mask_api_key(self.key)
            d["is_configured"] = bool(self.key and len(self.key) > 5)
        return d


class ApiKeyAlertTracker:
    """
    Tracks and rate-limits API key failure alerts.
    Enforces:
    - Maximum 4 notifications per day per provider/key.
    - Specific minimum interval (default 2 hours) between notifications.
    """

    def __init__(self, storage_path: Optional[Path] = None):
        if storage_path is None:
            base = Path(__file__).resolve().parent.parent / "output"
            base.mkdir(parents=True, exist_ok=True)
            self.storage_path = base / "api_alerts_history.json"
        else:
            self.storage_path = storage_path

        self._history: Dict[str, List[Dict[str, Any]]] = {}
        self._load_history()

    def _load_history(self):
        if self.storage_path.exists():
            try:
                data = json.loads(self.storage_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self._history = data
            except Exception as e:
                logger.warning(f"Could not load alert history: {e}")
                self._history = {}

    def _save_history(self):
        try:
            self.storage_path.parent.mkdir(parents=True, exist_ok=True)
            self.storage_path.write_text(json.dumps(self._history, indent=2), encoding="utf-8")
        except Exception as e:
            logger.warning(f"Could not save alert history: {e}")

    def should_alert(self, provider: str) -> bool:
        """Check if an alert is permitted under the 4-times-a-day and 2-hour interval limits."""
        now = time.time()
        provider_key = provider.lower().strip()
        records = self._history.get(provider_key, [])

        # Filter records to the last 24 hours (86,400 seconds)
        cutoff = now - 86400
        recent = [r for r in records if r.get("timestamp", 0) > cutoff]
        self._history[provider_key] = recent

        # 1. Check max 4 times per day
        if len(recent) >= MAX_ALERTS_PER_DAY:
            logger.info(f"Suppressed alert for {provider}: already reached {MAX_ALERTS_PER_DAY} alerts today.")
            return False

        # 2. Check minimum interval (2 hours) since last alert
        if recent:
            last_alert_time = max(r.get("timestamp", 0) for r in recent)
            if (now - last_alert_time) < MIN_ALERT_INTERVAL_SECONDS:
                logger.info(
                    f"Suppressed alert for {provider}: only {int(now - last_alert_time)}s since last alert "
                    f"(min interval: {MIN_ALERT_INTERVAL_SECONDS}s)."
                )
                return False

        return True

    def record_alert(self, provider: str, error_detail: str, key_hint: str = "") -> Optional[str]:
        """
        Record an alert if rate limits allow, and return the formatted short message.
        Returns None if rate-limited.
        """
        provider_key = provider.lower().strip()
        if not self.should_alert(provider_key):
            return None

        # Clean and categorize error reason
        reason = self._summarize_reason(error_detail)
        display_name = provider.replace("_", " ").title()
        if display_name.lower() == "nvidia nim":
            display_name = "NVIDIA NIM"
        elif display_name.lower() == "gemini":
            display_name = "Google Gemini"
        elif display_name.lower() == "groq":
            display_name = "Groq"

        hint_str = f" ({key_hint})" if key_hint else ""
        msg = f"Your {display_name} API key{hint_str} is not working due to {reason}. Please update it in API settings."

        # Record this alert
        now = time.time()
        if provider_key not in self._history:
            self._history[provider_key] = []
        self._history[provider_key].append({
            "timestamp": now,
            "reason": reason,
            "message": msg,
        })
        self._save_history()

        logger.warning(f"Generated rate-limited API alert for {provider}: {msg}")
        return msg

    def _summarize_reason(self, error_detail: str) -> str:
        """Extract a clear, concise reason from the error message."""
        err_lower = (error_detail or "").lower()
        if "401" in err_lower or "unauthorized" in err_lower or "invalid api key" in err_lower:
            return "authentication failure (401 Invalid Key)"
        if "403" in err_lower or "forbidden" in err_lower or "credit" in err_lower or "quota" in err_lower or "insufficient" in err_lower:
            return "quota exhausted or credits expired (403 Forbidden)"
        if "429" in err_lower or "rate limit" in err_lower or "resource_exhausted" in err_lower:
            return "rate limit exceeded (429 Too Many Requests)"
        if "timeout" in err_lower or "connection refused" in err_lower or "10061" in err_lower:
            return "network connection timeout"
        # Truncate any other error to 50 chars
        clean = re.sub(r"\s+", " ", error_detail).strip()
        if len(clean) > 50:
            clean = clean[:47] + "..."
        return clean or "an unexpected API error"

    def reset_provider(self, provider: str):
        """Clear alerts when a key is freshly updated by the user."""
        provider_key = provider.lower().strip()
        if provider_key in self._history:
            self._history.pop(provider_key, None)
            self._save_history()


class CustomKeysManager:
    """
    Manages custom user API keys with priority ordering,
    auto-detection, and synchronization with .env file.
    """

    def __init__(self, config_path: Optional[Path] = None, env_path: Optional[Path] = None):
        base = Path(__file__).resolve().parent.parent
        self.config_path = config_path or (base / "output" / "custom_api_keys.json")
        self.env_path = env_path or (base / ".env")
        self.alert_tracker = ApiKeyAlertTracker()
        self._keys: List[CustomKeyEntry] = []
        self.load()

    def load(self):
        """Load prioritized custom keys from JSON config or seed from .env."""
        if self.config_path.exists():
            try:
                data = json.loads(self.config_path.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    loaded = []
                    for idx, item in enumerate(data):
                        raw_key = item.get("key", "").strip()
                        det = detect_provider(raw_key)
                        provider = item.get("provider") or det["provider"]
                        entry = CustomKeyEntry(
                            id=item.get("id") or f"key_{idx + 1}",
                            key=raw_key,
                            provider=provider,
                            priority=int(item.get("priority", idx + 1)),
                            display_name=det["display_name"],
                            icon=det["icon"],
                            is_active=item.get("is_active", True),
                        )
                        loaded.append(entry)
                    # Sort by priority ascending
                    loaded.sort(key=lambda x: x.priority)
                    self._keys = loaded
                    return
            except Exception as e:
                logger.error(f"Error reading custom_api_keys.json: {e}")

        # Fallback: Seed initial list from .env
        self._seed_from_env()

    def _seed_from_env(self):
        """Seed the custom keys list from current .env variables in logical priority order."""
        seed_order = [
            ("GEMINI_API_KEY", "gemini"),
            ("GROQ_API_KEY", "groq"),
            ("NVIDIA_NIM_API_KEY", "nvidia_nim"),
        ]
        self._keys = []
        priority = 1
        for env_var, fallback_prov in seed_order:
            val = os.getenv(env_var, "").strip()
            if val and not val.startswith("your_") and val != "nvapi-...":
                det = detect_provider(val)
                prov = det["provider"] if det["provider"] != "unknown" else fallback_prov
                self._keys.append(CustomKeyEntry(
                    id=f"key_{priority}",
                    key=val,
                    provider=prov,
                    priority=priority,
                    display_name=det["display_name"],
                    icon=det["icon"],
                    is_active=True,
                ))
                priority += 1

        # If empty, add at least one blank slot
        if not self._keys:
            self._keys.append(CustomKeyEntry(
                id="key_1",
                key="",
                provider="gemini",
                priority=1,
                display_name="Google Gemini",
                icon="✨",
                is_active=True,
            ))
        self._save_config()

    def _save_config(self):
        """Save keys list to JSON storage."""
        try:
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            serializable = [asdict(k) for k in self._keys]
            self.config_path.write_text(json.dumps(serializable, indent=2), encoding="utf-8")
        except Exception as e:
            logger.error(f"Failed to save custom_api_keys.json: {e}")

    def get_keys(self, masked: bool = False) -> List[Dict[str, Any]]:
        """Return list of keys in priority order."""
        self._keys.sort(key=lambda x: x.priority)
        return [k.to_dict(masked=masked) for k in self._keys]

    def save_keys(self, entries: List[Dict[str, Any]]) -> List[str]:
        """
        Update the custom prioritized keys list, persist to JSON,
        and synchronize the highest priority key for each provider into .env.
        """
        updated_providers = set()
        new_list: List[CustomKeyEntry] = []

        for idx, item in enumerate(entries):
            raw_key = (item.get("key") or "").strip()
            # If masked value was sent back unchanged, keep the existing key
            if "••••" in raw_key:
                existing = next((k for k in self._keys if k.id == item.get("id")), None)
                if existing:
                    raw_key = existing.key

            if not raw_key:
                continue

            det = detect_provider(raw_key)
            prov = item.get("provider") or det["provider"]
            if prov == "unknown" or prov == "custom":
                prov = det["provider"]

            priority = int(item.get("priority", idx + 1))
            entry = CustomKeyEntry(
                id=item.get("id") or f"key_{idx + 1}",
                key=raw_key,
                provider=prov,
                priority=priority,
                display_name=det["display_name"],
                icon=det["icon"],
                is_active=item.get("is_active", True),
            )
            new_list.append(entry)
            updated_providers.add(prov)
            # Reset alert count for freshly saved provider
            self.alert_tracker.reset_provider(prov)

        new_list.sort(key=lambda x: x.priority)
        # Re-index priorities 1..N
        for idx, entry in enumerate(new_list):
            entry.priority = idx + 1

        self._keys = new_list
        self._save_config()
        self._sync_to_env()

        return list(updated_providers)

    def _sync_to_env(self):
        """Sync top priority keys for each provider to .env file and os.environ."""
        best_gemini = next((k.key for k in self._keys if k.provider == "gemini" and k.key), None)
        best_groq = next((k.key for k in self._keys if k.provider == "groq" and k.key), None)
        best_nvidia = next((k.key for k in self._keys if k.provider == "nvidia_nim" and k.key), None)

        env_map = {}
        if self.env_path.exists():
            for line in self.env_path.read_text(encoding="utf-8").splitlines():
                line_clean = line.strip()
                if line_clean and not line_clean.startswith("#") and "=" in line_clean:
                    k, v = line_clean.split("=", 1)
                    env_map[k.strip()] = v.strip()

        if best_gemini:
            env_map["GEMINI_API_KEY"] = best_gemini
            os.environ["GEMINI_API_KEY"] = best_gemini
        if best_groq:
            env_map["GROQ_API_KEY"] = best_groq
            os.environ["GROQ_API_KEY"] = best_groq
        if best_nvidia:
            env_map["NVIDIA_NIM_API_KEY"] = best_nvidia
            os.environ["NVIDIA_NIM_API_KEY"] = best_nvidia

        out_lines = [
            "# ============================================",
            "# OrchestraAI / DARKI — Environment Config",
            "# ============================================",
            "",
        ]
        for k, v in env_map.items():
            out_lines.append(f"{k}={v}")

        self.env_path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")


# Global singleton instance
custom_keys_manager = CustomKeysManager()

