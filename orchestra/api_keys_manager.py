"""
OrchestraAI — Custom API Keys & Alert Rate-Limiter Manager
==========================================================
Manages custom API key auto-detection, prioritization, .env sync,
and rate-limited notification alerts (max 4/day, min 2h interval).
"""

import json
import logging
import os
import re
import threading
import time
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("orchestra.api_keys_manager")

MAX_ALERTS_PER_DAY = 4
MIN_ALERT_INTERVAL_SECONDS = 7200

_PROVIDER_PREFIX_RULES = (
    (("AIzaSy", "AIza", "AQ.", "ya29."), "gemini", "Google Gemini", "✨"),
    (("gsk_",), "groq", "Groq", "⚡"),
    (("nvapi-",), "nvidia_nim", "NVIDIA NIM", "🟢"),
    (("sk-ant-",), "claude", "Anthropic Claude", "🟣"),
    (("sk-or-",), "openrouter", "OpenRouter", "🌐"),
)

_PROVIDER_ENV_VARS = (
    ("gemini", "GEMINI_API_KEY"),
    ("groq", "GROQ_API_KEY"),
    ("nvidia_nim", "NVIDIA_NIM_API_KEY"),
    ("openrouter", "OPENROUTER_API_KEY"),
)

_ENV_SEED_ORDER = (
    ("GROQ_API_KEY", "groq"),
    ("NVIDIA_NIM_API_KEY", "nvidia_nim"),
    ("GEMINI_API_KEY", "gemini"),
    ("OPENROUTER_API_KEY", "openrouter"),
)


def detect_provider(key: str) -> Dict[str, str]:
    """Auto-detect the LLM provider based on API key prefix or endpoint pattern."""
    k = (key or "").strip()
    if not k:
        return {"provider": "unknown", "display_name": "Enter API key...", "icon": "🔑"}
    for prefixes, prov, disp, icon in _PROVIDER_PREFIX_RULES:
        if k.startswith(prefixes):
            return {"provider": prov, "display_name": disp, "icon": icon}
    if k.startswith("sk-proj-") or (k.startswith("sk-") and len(k) >= 20):
        return {"provider": "openai", "display_name": "OpenAI / Compatible", "icon": "🧠"}
    if k.startswith(("http://", "https://")) or ":11434" in k:
        return {"provider": "ollama", "display_name": "Ollama (Local)", "icon": "🦙"}
    return {"provider": "custom", "display_name": "Custom Key", "icon": "🔑"}


def mask_api_key(key: Optional[str]) -> str:
    """Mask an API key for safe UI display (e.g. gsk_••••••••••••eLK6)."""
    if not key or len(key) < 8:
        return ""
    return f"{key[:4]}••••••••••••{key[-4:]}"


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
    """Tracks and rate-limits API key failure alerts (max 4/day, min 2h spacing)."""

    def __init__(self, storage_path: Optional[Path] = None):
        if storage_path is None:
            base = Path(__file__).resolve().parent.parent / "output"
            base.mkdir(parents=True, exist_ok=True)
            self.storage_path = base / "api_alerts_history.json"
        else:
            self.storage_path = storage_path
        self._lock = threading.RLock()
        self._history: Dict[str, List[Dict[str, Any]]] = {}
        self._load_history()

    def _load_history(self):
        with self._lock:
            if self.storage_path.exists():
                try:
                    data = json.loads(self.storage_path.read_text(encoding="utf-8"))
                    if isinstance(data, dict):
                        self._history = data
                except Exception as e:
                    logger.warning(f"Could not load alert history: {e}")
                    self._history = {}

    def _save_history(self):
        with self._lock:
            try:
                self.storage_path.parent.mkdir(parents=True, exist_ok=True)
                self.storage_path.write_text(json.dumps(self._history, indent=2), encoding="utf-8")
            except Exception as e:
                logger.warning(f"Could not save alert history: {e}")

    def should_alert(self, provider: str) -> bool:
        """Check whether an alert is permitted under daily/interval limits."""
        with self._lock:
            now = time.time()
            provider_key = provider.lower().strip()
            recent = [r for r in self._history.get(provider_key, []) if r.get("timestamp", 0) > (now - 86400)]
            self._history[provider_key] = recent
            if len(recent) >= MAX_ALERTS_PER_DAY:
                return False
            if recent and (now - max(r.get("timestamp", 0) for r in recent)) < MIN_ALERT_INTERVAL_SECONDS:
                return False
            return True

    def record_alert(self, provider: str, error_detail: str, key_hint: str = "") -> Optional[str]:
        """Record an alert if limits allow, returning formatted short message or None."""
        with self._lock:
            provider_key = provider.lower().strip()
            if not self.should_alert(provider_key):
                return None
            reason = self._summarize_reason(error_detail)
            display_names = {"nvidia nim": "NVIDIA NIM", "gemini": "Google Gemini", "groq": "Groq", "openrouter": "OpenRouter"}
            raw_title = provider.replace("_", " ").title()
            display_name = display_names.get(raw_title.lower(), raw_title)
            hint_str = f" ({key_hint})" if key_hint else ""
            msg = f"Your {display_name} API key{hint_str} is not working due to {reason}. Please update it in API settings."
            self._history.setdefault(provider_key, []).append(
                {"timestamp": time.time(), "reason": reason, "message": msg}
            )
            self._save_history()
            logger.warning(f"Generated rate-limited API alert for {provider}: {msg}")
            return msg

    def _summarize_reason(self, error_detail: str) -> str:
        err = (error_detail or "").lower()
        if any(tok in err for tok in ("401", "unauthorized", "invalid api key")):
            return "authentication failure (401 Invalid Key)"
        if any(tok in err for tok in ("403", "forbidden", "credit", "quota", "insufficient")):
            return "quota exhausted or credits expired (403 Forbidden)"
        if any(tok in err for tok in ("429", "rate limit", "resource_exhausted")):
            return "rate limit exceeded (429 Too Many Requests)"
        if any(tok in err for tok in ("timeout", "connection refused", "10061")):
            return "network connection timeout"
        clean = re.sub(r"\s+", " ", error_detail or "").strip()
        return (clean[:47] + "...") if len(clean) > 50 else (clean or "an unexpected API error")

    def reset_provider(self, provider: str):
        """Clear alerts when a key is freshly updated."""
        with self._lock:
            norm = (provider or "").lower().strip()
            if not norm:
                return
            variants = {norm, norm.replace("_", " "), norm.replace(" ", "_")}
            if norm == "google gemini":
                variants.add("gemini")
            elif norm == "gemini":
                variants.add("google gemini")
            removed = False
            for key in variants:
                if self._history.pop(key, None) is not None:
                    removed = True
            if removed:
                self._save_history()


class CustomKeysManager:
    """Manages prioritized API keys with auto-detection, JSON persistence, and .env sync."""

    def __init__(self, config_path: Optional[Path] = None, env_path: Optional[Path] = None):
        base = Path(__file__).resolve().parent.parent
        self.config_path = config_path or (base / "output" / "custom_api_keys.json")
        self.env_path = env_path or (base / ".env")
        self.alert_tracker = ApiKeyAlertTracker()
        self._lock = threading.RLock()
        self._keys: List[CustomKeyEntry] = []
        self.load()

    def _read_env_dict(self) -> Dict[str, str]:
        env_map: Dict[str, str] = {}
        if self.env_path.exists():
            try:
                for line in self.env_path.read_text(encoding="utf-8").splitlines():
                    clean = line.strip()
                    if clean and not clean.startswith("#") and "=" in clean:
                        k, v = clean.split("=", 1)
                        env_map[k.strip()] = v.strip()
            except Exception as e:
                logger.error(f"Error reading .env: {e}")
        return env_map

    @staticmethod
    def _unique_key_id(candidate: Optional[str], used_ids: set[str]) -> str:
        if candidate and candidate not in used_ids:
            used_ids.add(candidate)
            return candidate
        n = 1
        while f"key_{n}" in used_ids:
            n += 1
        kid = f"key_{n}"
        used_ids.add(kid)
        return kid

    def load(self, write_if_unchanged: bool = True):
        """Load prioritized custom keys from JSON config and merge keys present in .env."""
        with self._lock:
            existing_by_val: Dict[str, CustomKeyEntry] = {}
            used_ids: set[str] = set()
            repaired_ids = False
            if self.config_path.exists():
                try:
                    data = json.loads(self.config_path.read_text(encoding="utf-8"))
                    if isinstance(data, list):
                        for idx, item in enumerate(data):
                            raw_key = (item.get("key") or "").strip()
                            if not raw_key:
                                continue
                            det = detect_provider(raw_key)
                            raw_id = item.get("id")
                            kid = self._unique_key_id(raw_id, used_ids)
                            if raw_id != kid:
                                repaired_ids = True
                            existing_by_val[raw_key] = CustomKeyEntry(
                                id=kid,
                                key=raw_key,
                                provider=item.get("provider") or det["provider"],
                                priority=int(item.get("priority", idx + 1)),
                                display_name=det["display_name"],
                                icon=det["icon"],
                                is_active=item.get("is_active", True),
                            )
                except Exception as e:
                    logger.error(f"Error reading custom_api_keys.json: {e}")

            added_from_env = False
            env_map = self._read_env_dict()
            for env_var, fallback_prov in _ENV_SEED_ORDER:
                val = env_map.get(env_var, "").strip()
                if val and not val.startswith("your_") and val != "nvapi-..." and val not in existing_by_val:
                    det = detect_provider(val)
                    existing_by_val[val] = CustomKeyEntry(
                        id=self._unique_key_id(None, used_ids),
                        key=val,
                        provider=det["provider"] if det["provider"] != "unknown" else fallback_prov,
                        priority=len(existing_by_val) + 1,
                        display_name=det["display_name"],
                        icon=det["icon"],
                        is_active=True,
                    )
                    added_from_env = True

            loaded = sorted(existing_by_val.values(), key=lambda x: x.priority)
            for idx, entry in enumerate(loaded):
                entry.priority = idx + 1
            self._keys = loaded
            if write_if_unchanged or added_from_env or repaired_ids:
                self._save_config()

    def _save_config(self):
        with self._lock:
            try:
                self.config_path.parent.mkdir(parents=True, exist_ok=True)
                self.config_path.write_text(json.dumps([asdict(k) for k in self._keys], indent=2), encoding="utf-8")
            except Exception as e:
                logger.error(f"Failed to save custom_api_keys.json: {e}")

    def get_keys(self, masked: bool = False) -> List[Dict[str, Any]]:
        """Return list of keys in priority order without rewriting disk unless .env added new keys."""
        with self._lock:
            self.load(write_if_unchanged=False)
            self._keys.sort(key=lambda x: x.priority)
            return [k.to_dict(masked=masked) for k in self._keys]

    def save_keys(self, entries: List[Dict[str, Any]]) -> List[str]:
        """Update prioritized keys list, persist to JSON, and sync .env."""
        with self._lock:
            updated_providers = set()
            new_list: List[CustomKeyEntry] = []
            used_ids: set[str] = set()

            for idx, item in enumerate(entries):
                raw_key = (item.get("key") or "").strip()
                if "••••" in raw_key:
                    item_id, item_prov = item.get("id"), item.get("provider")
                    existing = (
                        next((k for k in self._keys if k.id == item_id and (not item_prov or k.provider == item_prov)), None)
                        or next((k for k in self._keys if item_prov and k.provider == item_prov), None)
                        or next((k for k in self._keys if item_id and k.id == item_id), None)
                    )
                    if existing:
                        raw_key = existing.key
                if not raw_key:
                    continue

                det = detect_provider(raw_key)
                prov = item.get("provider") or det["provider"]
                if prov in ("unknown", "custom"):
                    prov = det["provider"]

                new_list.append(CustomKeyEntry(
                    id=self._unique_key_id(item.get("id"), used_ids),
                    key=raw_key,
                    provider=prov,
                    priority=int(item.get("priority", idx + 1)),
                    display_name=det["display_name"],
                    icon=det["icon"],
                    is_active=item.get("is_active", True),
                ))
                updated_providers.add(prov)
                self.alert_tracker.reset_provider(prov)

            new_list.sort(key=lambda x: x.priority)
            for idx, entry in enumerate(new_list):
                entry.priority = idx + 1

            self._keys = new_list
            self._save_config()
            self._sync_to_env()
            return list(updated_providers)

    def set_provider_keys(self, updates: Dict[str, str]) -> List[str]:
        """Update or insert primary key per provider (for single-key settings forms)."""
        with self._lock:
            self.load(write_if_unchanged=False)
            self._keys.sort(key=lambda x: x.priority)
            updated_providers: List[str] = []
            used_ids = {k.id for k in self._keys if k.id}

            for prov, raw_val in updates.items():
                cleaned = (raw_val or "").strip()
                if not cleaned:
                    continue
                det = detect_provider(cleaned)
                existing_idx = next(
                    (i for i, k in enumerate(self._keys) if k.provider == prov and k.is_active),
                    next((i for i, k in enumerate(self._keys) if k.provider == prov), None),
                )
                self._keys = [
                    k for i, k in enumerate(self._keys)
                    if i == existing_idx or k.key != cleaned
                ]
                existing_idx = next(
                    (i for i, k in enumerate(self._keys) if k.provider == prov and k.is_active),
                    next((i for i, k in enumerate(self._keys) if k.provider == prov), None),
                )
                disp = det["display_name"] if det["provider"] not in ("unknown", "custom") else prov.replace("_", " ").title()
                icon = det["icon"]
                if existing_idx is not None:
                    old = self._keys[existing_idx]
                    self._keys[existing_idx] = CustomKeyEntry(
                        id=old.id,
                        key=cleaned,
                        provider=prov,
                        priority=old.priority,
                        display_name=disp,
                        icon=icon,
                        is_active=True,
                    )
                else:
                    self._keys.append(CustomKeyEntry(
                        id=self._unique_key_id(None, used_ids),
                        key=cleaned,
                        provider=prov,
                        priority=len(self._keys) + 1,
                        display_name=disp,
                        icon=icon,
                        is_active=True,
                    ))
                self.alert_tracker.reset_provider(prov)
                if prov not in updated_providers:
                    updated_providers.append(prov)

            self._keys.sort(key=lambda x: x.priority)
            for idx, entry in enumerate(self._keys):
                entry.priority = idx + 1

            self._save_config()
            self._sync_to_env()
            return updated_providers

    def _sync_to_env(self):
        """Sync top-priority active key per provider into .env and process env."""
        with self._lock:
            env_map = self._read_env_dict()
            for prov, env_var in _PROVIDER_ENV_VARS:
                best = next((k.key for k in self._keys if k.provider == prov and k.is_active and k.key), None)
                if best:
                    env_map[env_var] = best
                    os.environ[env_var] = best
                else:
                    env_map[env_var] = ""
                    os.environ.pop(env_var, None)

            out_lines = [
                "# ============================================",
                "# OrchestraAI / DARKI — Environment Config",
                "# ============================================",
                "",
                *[f"{k}={v}" for k, v in env_map.items()],
            ]
            self.env_path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")


custom_keys_manager = CustomKeysManager()
