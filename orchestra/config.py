"""
OrchestraAI — Configuration Module
===================================
Loads API keys, defines model routing table, and manages all settings.
"""

import os
import sys
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv


# ============================================
# Load environment variables
# ============================================
# Look for .env in the project root (two levels up from this file) or next to the executable if frozen
if getattr(sys, 'frozen', False):
    PROJECT_ROOT = Path(sys.executable).parent
else:
    PROJECT_ROOT = Path(__file__).resolve().parent.parent

ENV_PATH = PROJECT_ROOT / ".env"
load_dotenv(ENV_PATH)


# ============================================
# Task Types — what the classifier outputs
# ============================================
class TaskType(Enum):
    """Categories of tasks that the classifier can identify."""
    DEEP_REASONING = "deep_reasoning"
    CODE_GENERATION = "code_generation"
    CREATIVE = "creative"
    FAST_UTILITY = "fast_utility"
    IMAGE_GENERATION = "image_generation"
    WEB_SCRAPE = "web_scrape"
    SYSTEM_COMMAND = "system_command"
    WEB_SEARCH = "web_search"
    GENERAL = "general"
    AGENTIC_CHAIN = "agentic_chain"


# ============================================
# Provider Registry
# ============================================
class ProviderName(Enum):
    """Supported LLM API providers."""
    NVIDIA_NIM = "nvidia_nim"
    GROQ = "groq"
    OLLAMA = "ollama"
    GEMINI = "gemini"       # Kept solely for image generation (Imagen 3)
    OPENROUTER = "openrouter"


# ============================================
# Model Configuration
# ============================================
@dataclass
class ModelConfig:
    """Configuration for a specific model on a specific provider."""
    provider: ProviderName
    model_id: str
    display_name: str
    max_tokens: int = 4096
    temperature: float = 0.7
    supports_images: bool = False
    supports_vision: bool = False


# ============================================
# Pre-defined Models
# ============================================
MODELS = {
    # --- NVIDIA NIM (Free tier — primary heavy-lift models) ---
    "nim-llama": ModelConfig(
        provider=ProviderName.NVIDIA_NIM,
        model_id="nvidia/nemotron-3.5-lightning-30b-a3b",
        display_name="Nemotron 3.5 30B (NVIDIA NIM)",
        max_tokens=4096,
        temperature=0.7,
    ),
    "nim-deepseek": ModelConfig(
        provider=ProviderName.NVIDIA_NIM,
        model_id="nvidia/nemotron-3-super-120b-a12b",
        display_name="Nemotron Super 120B (NVIDIA NIM)",
        max_tokens=4096,
        temperature=0.6,
    ),

    # --- Groq (Ultra-fast LPU inference — high intelligence & sub-second speed) ---
    "groq-llama": ModelConfig(
        provider=ProviderName.GROQ,
        model_id="qwen/qwen3.8-27b",
        display_name="Qwen 3.8 27B (Groq)",
        max_tokens=4096,
        temperature=0.7,
    ),
    "groq-deepseek": ModelConfig(
        provider=ProviderName.GROQ,
        model_id="openai/gpt-oss-120b",
        display_name="GPT-OSS 120B (Groq)",
        max_tokens=4096,
        temperature=0.6,
    ),
    "groq-vision": ModelConfig(
        provider=ProviderName.GROQ,
        model_id="meta-llama/llama-4-scout-17b-16e-instruct",
        display_name="Llama 4 Scout Vision (Groq)",
        max_tokens=4096,
        temperature=0.5,
        supports_vision=True,
    ),

    # --- Local Ollama (100% offline fallback) ---
    "local-llama": ModelConfig(
        provider=ProviderName.OLLAMA,
        model_id=os.getenv("OLLAMA_MODEL", "llama3.2"),
        display_name="Local Llama (Ollama)",
        max_tokens=4096,
        temperature=0.7,
    ),

    # --- Google Gemini (High-Intelligence Text, Multimodal & Images) ---
    "gemini-flash": ModelConfig(
        provider=ProviderName.GEMINI,
        model_id="gemini-3.5-flash",
        display_name="Gemini 3.5 Flash",
        max_tokens=4096,
        temperature=0.7,
        supports_vision=True,
    ),
    "gemini-pro": ModelConfig(
        provider=ProviderName.GEMINI,
        model_id="gemini-3.6-flash",
        display_name="Gemini 3.6 Flash",
        max_tokens=4096,
        temperature=0.7,
        supports_vision=True,
    ),
    "gemini-imagen": ModelConfig(
        provider=ProviderName.GEMINI,
        model_id="imagen-3.0-generate-002",
        display_name="Imagen 3",
        supports_images=True,
    ),

    # --- OpenRouter (Unrestricted & Vision Free Router fallback) ---
    "openrouter-hermes": ModelConfig(
        provider=ProviderName.OPENROUTER,
        model_id=os.getenv("OPENROUTER_MODEL", "openrouter/free") or "openrouter/free",
        display_name="OpenRouter Free (Hermes / Auto)",
        max_tokens=4096,
        temperature=0.8,
    ),
    "openrouter-vision": ModelConfig(
        provider=ProviderName.OPENROUTER,
        model_id="nvidia/nemotron-3.5-super-vl:free",
        display_name="Nemotron 3.5 Super VL (OpenRouter)",
        max_tokens=4096,
        temperature=0.5,
        supports_vision=True,
    ),
}


# ============================================
# Routing Table — Task → Model mapping
# ============================================
@dataclass
class RouteConfig:
    """Defines primary and fallback model for a task type."""
    primary: str        # Key into MODELS dict
    fallback: str       # Key into MODELS dict
    description: str    # Human-readable description


ROUTING_TABLE: dict[TaskType, RouteConfig] = {
    TaskType.DEEP_REASONING: RouteConfig(
        primary="groq-deepseek",
        fallback="gemini-pro",
        description="Complex analysis, math, logic, multi-step reasoning",
    ),
    TaskType.CODE_GENERATION: RouteConfig(
        primary="groq-deepseek",
        fallback="gemini-pro",
        description="Write, debug, explain, or review code",
    ),
    TaskType.CREATIVE: RouteConfig(
        primary="groq-deepseek",
        fallback="gemini-pro",
        description="Brainstorming, creative writing, content generation",
    ),
    TaskType.FAST_UTILITY: RouteConfig(
        primary="groq-llama",
        fallback="gemini-flash",
        description="Formatting, extraction, classification, quick summaries",
    ),
    TaskType.IMAGE_GENERATION: RouteConfig(
        primary="gemini-imagen",
        fallback="gemini-imagen",  # Pollinations.ai fallback handled in router code
        description="Generate images from text prompts",
    ),
    TaskType.WEB_SCRAPE: RouteConfig(
        primary="groq-llama",
        fallback="gemini-flash",
        description="Scrape a URL and summarize/analyze its content",
    ),
    TaskType.GENERAL: RouteConfig(
        primary="groq-deepseek",
        fallback="gemini-pro",
        description="General conversation and Q&A",
    ),
    TaskType.SYSTEM_COMMAND: RouteConfig(
        primary="groq-llama",
        fallback="gemini-flash",
        description="Launch local applications or open websites in specific browsers",
    ),
    TaskType.WEB_SEARCH: RouteConfig(
        primary="groq-deepseek",
        fallback="gemini-pro",
        description="Search the web for real-time information using DuckDuckGo",
    ),
    TaskType.AGENTIC_CHAIN: RouteConfig(
        primary="groq-deepseek",
        fallback="nim-deepseek",
        description="Plan and execute multi-step complex workflows",
    ),
}


# ============================================
# API Key Management
# ============================================
@dataclass
class APIKeys:
    """Container for all API keys."""
    nvidia_nim: Optional[str] = None
    groq: Optional[str] = None
    gemini: Optional[str] = None     # Kept solely for image generation
    openrouter: Optional[str] = None
    ollama_host: Optional[str] = None
    ollama_model: Optional[str] = None

    @classmethod
    def from_env(cls) -> "APIKeys":
        """Load API keys from environment variables."""
        return cls(
            nvidia_nim=os.getenv("NVIDIA_NIM_API_KEY"),
            groq=os.getenv("GROQ_API_KEY"),
            gemini=os.getenv("GEMINI_API_KEY"),
            openrouter=os.getenv("OPENROUTER_API_KEY"),
            ollama_host=os.getenv("OLLAMA_HOST", "http://localhost:11434"),
            ollama_model=os.getenv("OLLAMA_MODEL", "llama3.2"),
        )

    def get_key(self, provider: ProviderName) -> Optional[str]:
        """Get the API key for a specific provider."""
        key_map = {
            ProviderName.NVIDIA_NIM: self.nvidia_nim,
            ProviderName.GROQ: self.groq,
            ProviderName.GEMINI: self.gemini,
            ProviderName.OPENROUTER: self.openrouter,
            ProviderName.OLLAMA: self.ollama_host,
        }
        return key_map.get(provider)

    def validate(self) -> dict[ProviderName, bool]:
        """Check which providers have valid (non-empty) keys configured."""
        return {
            ProviderName.NVIDIA_NIM: bool(self.nvidia_nim and self.nvidia_nim != "your_nvidia_nim_api_key_here"),
            ProviderName.GROQ: bool(self.groq and self.groq != "your_groq_api_key_here"),
            ProviderName.GEMINI: bool(self.gemini and self.gemini != "your_gemini_api_key_here"),
            ProviderName.OPENROUTER: bool(self.openrouter and not self.openrouter.startswith("your_openrouter")),
            ProviderName.OLLAMA: bool(self.ollama_host),
        }


# ============================================
# Application Settings
# ============================================
def _parse_json_env(var_name: str, expected_type: type):
    if raw := os.getenv(var_name):
        try:
            import json as _json
            parsed = _json.loads(raw)
            if isinstance(parsed, expected_type):
                return parsed
        except Exception as e:
            if expected_type is dict:
                import logging as _logging
                _logging.getLogger("orchestra.config").error(f"Error parsing {var_name} JSON: {e}")
    return expected_type()


def write_env_updates(env_path: Path, updates: dict[str, str], sync_os_env: bool = True) -> None:
    """Safely update specified keys in a .env file while preserving unrelated lines."""
    if not updates:
        return
    lines = env_path.read_text(encoding="utf-8").splitlines(keepends=True) if env_path.exists() else []
    new_lines, written = [], set()
    for line in lines:
        key = next((k for k in updates if line.strip().startswith(f"{k}=")), None)
        if key:
            new_lines.append(f"{key}={updates[key]}\n")
            written.add(key)
        else:
            new_lines.append(line)
    for key, val in updates.items():
        if key not in written:
            if new_lines and not new_lines[-1].endswith("\n"):
                new_lines[-1] += "\n"
            new_lines.append(f"{key}={val}\n")
        if sync_os_env:
            os.environ[key] = val
    env_path.write_text("".join(new_lines), encoding="utf-8")


@dataclass
class AppSettings:
    """Global application settings."""
    # Paths
    project_root: Path = field(default_factory=lambda: PROJECT_ROOT)
    output_code_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "output" / "code")
    output_images_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "output" / "images")

    # Retry & timeout
    max_retries: int = 1
    request_timeout: int = 30  # seconds
    retry_delay: float = 0.5   # seconds between retries

    # Memory
    max_history_turns: int = 20  # Keep last N conversation turns

    # Classifier
    classifier_model: str = "groq-llama"

    # Display
    app_name: str = "DARKI"
    app_version: str = "1.0.0"
    app_tagline: str = "Your Personal AI Friend & Work Companion"
    user_name: str = field(default_factory=lambda: os.getenv("USER_NAME", "Suyash"))

    # Voice / TTS Settings
    voice_enabled: bool = field(default_factory=lambda: os.getenv("VOICE_ENABLED", "false").lower() == "true")
    voice_mode: str = field(default_factory=lambda: os.getenv("VOICE_MODE", "offline"))  # "offline" or "online"
    voice_name: Optional[str] = field(default_factory=lambda: os.getenv("VOICE_NAME", "en-US-GuyNeural"))

    # Context Awareness & Desktop Startup Settings
    context_awareness: bool = field(default_factory=lambda: os.getenv("CONTEXT_AWARENESS", "true").lower() == "true")  # Track active window for system prompt injection
    autostart_enabled: bool = field(default_factory=lambda: os.getenv("AUTOSTART_ENABLED", "true").lower() == "true")
    ui_sound_effects_enabled: bool = field(default_factory=lambda: os.getenv("UI_SOUND_EFFECTS", "true").lower() == "true")
    character_tint_enabled: bool = field(default_factory=lambda: os.getenv("CHARACTER_TINT_ENABLED", "false").lower() == "true")
    wizard_completed: bool = field(default_factory=lambda: os.getenv("WIZARD_COMPLETED", "false").lower() == "true")
    openrouter_model: str = field(default_factory=lambda: os.getenv("OPENROUTER_MODEL", "openrouter/free") or "openrouter/free")

    # SMTP Settings (Optional, for background email fallback)
    smtp_server: Optional[str] = field(default_factory=lambda: os.getenv("SMTP_SERVER"))
    smtp_port: int = field(default_factory=lambda: int(os.getenv("SMTP_PORT", "587")) if os.getenv("SMTP_PORT") else 587)
    smtp_email: Optional[str] = field(default_factory=lambda: os.getenv("SMTP_EMAIL"))
    smtp_password: Optional[str] = field(default_factory=lambda: os.getenv("SMTP_PASSWORD"))

    # IMAP Settings (Optional, for background email checking fallback)
    # Supports multi-account via IMAP_ACCOUNTS JSON, or single account via individual vars.
    imap_server: Optional[str] = field(default_factory=lambda: os.getenv("IMAP_SERVER"))
    imap_port: int = field(default_factory=lambda: int(os.getenv("IMAP_PORT", "993")) if os.getenv("IMAP_PORT") else 993)
    imap_email: Optional[str] = field(default_factory=lambda: os.getenv("IMAP_EMAIL"))
    imap_password: Optional[str] = field(default_factory=lambda: os.getenv("IMAP_PASSWORD"))

    def get_imap_accounts(self) -> list:
        """Return list of active IMAP account dicts with configured passwords."""
        import logging as _logging
        logger = _logging.getLogger("orchestra.config")

        password_map = {k.lower().strip(): v for k, v in _parse_json_env("IMAP_PASSWORDS", dict).items()}
        account_overrides: dict[str, dict] = {}
        for acc in _parse_json_env("IMAP_ACCOUNTS", list):
            em = acc.get("email", "").lower().strip()
            if em:
                account_overrides[em] = acc
                if acc.get("password"):
                    password_map[em] = acc["password"]
        if self.imap_email and self.imap_password:
            password_map[self.imap_email.lower().strip()] = self.imap_password

        temp_domains = {"daypey.com", "advitize.com", "mailinator.com", "10minutemail.com", "tempmail.com"}
        host_hints = (
            (("@outlook.com", "@hotmail.com", "@live.com"), "imap-mail.outlook.com"),
            (("@yahoo.com",), "imap.mail.yahoo.com"),
            (("@icloud.com",), "imap.mail.me.com"),
        )
        accounts = []
        for email, password in password_map.items():
            domain = email.split("@")[-1] if "@" in email else ""
            if domain in temp_domains or not password or "YOUR_" in password or "PASSWORD" in password:
                continue
            server = next((host for domains, host in host_hints if any(d in email for d in domains)), "imap.gmail.com")
            ovr = account_overrides.get(email, {})
            accounts.append({
                "server": ovr.get("server") or server,
                "port": int(ovr["port"]) if ovr.get("port") else 993,
                "email": email,
                "password": password,
            })

        logger.info(f"Dynamically loaded {len(accounts)} configured email accounts for monitoring.")
        return accounts



    def ensure_dirs(self):
        """Create output directories if they don't exist."""
        self.output_code_dir.mkdir(parents=True, exist_ok=True)
        self.output_images_dir.mkdir(parents=True, exist_ok=True)


# ============================================
# Global singletons — import these elsewhere
# ============================================
settings = AppSettings()
api_keys = APIKeys.from_env()


def set_openrouter_model(model_id: str) -> str:
    """Update active OpenRouter model ID across runtime settings and registry."""
    cleaned = (model_id or "").strip() or "openrouter/free"
    settings.openrouter_model = cleaned
    if "openrouter-hermes" in MODELS:
        MODELS["openrouter-hermes"].model_id = cleaned
    os.environ["OPENROUTER_MODEL"] = cleaned
    return cleaned
