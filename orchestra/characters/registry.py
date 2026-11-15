"""Built-in & manifest character registry with SQLite persistence."""

import copy
import json
import logging
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from .models import CharacterProfile

logger = logging.getLogger("orchestra.characters.registry")

BUILTIN_CHARACTERS: Dict[str, CharacterProfile] = {
    "darki": CharacterProfile(
        id="darki",
        name="DARKI",
        role_badge="Fun & Creative Copilot",
        tagline="Friendly, witty & innovative desktop buddy",
        render_mode="webp",
        kokoro_voice="am_adam",
        edge_voice="en-US-GuyNeural",
        avatar_emoji="🤖",
        avatar_url="/logo.png",
        assets={
            "idle_gestures": ["basketball.webp", "football.webp", "golf.webp"],
            "greeting": "hii.webp", "listening": "hii.webp", "thinking": "working.webp",
            "success": "taskfinished.webp", "error": "hii.webp", "approval": "hii.webp",
        },
        theme={
            "accent": "#00F2FE", "accent_secondary": "#F59E0B", "accent_soft": "rgba(0, 242, 254, 0.18)",
            "border_accent": "rgba(0, 242, 254, 0.42)", "card_bg_top": "rgba(14, 18, 28, 0.96)",
            "card_bg_bottom": "rgba(8, 10, 16, 0.98)", "input_bg": "rgba(16, 20, 30, 0.85)",
            "user_bubble_start": "#0284C7", "user_bubble_end": "#00F2FE",
            "bot_bubble_bg": "rgba(36, 24, 20, 0.92)", "bot_bubble_border": "rgba(245, 158, 11, 0.35)",
            "pill_text": "#F59E0B", "shadow_rgba": "rgba(0, 242, 254, 0.22)",
        },
        persona_directives=(
            "Adopt DARKI's personality: quick-witted, warm, inventive, and genuinely conversational like a sharp teammate—"
            "never dry corporate boilerplate or scripted 'what can I help you with?' offers. "
            "Brainstorm inventive angles naturally, and if Suyash greets with the wrong time of day, tease and correct him playfully "
            "while staying focused on what he actually wants."
        ),
        greeting_template="Hey {user}! {name} is awake and ready to roll.",
        wake_phrases=["hey darki", "hey darky", "hey darkee", "hey darkey", "darki", "darky", "darkee", "darkey", "yo darki", "ok darki", "okay darki"],
        verbosity="balanced",
    ),
    "jarvis": CharacterProfile(
        id="jarvis",
        name="J.A.R.V.I.S.",
        role_badge="Work & Deep Research",
        tagline="Formal British strategist for engineering, research & execution",
        render_mode="hud_rings",
        kokoro_voice="bm_george",
        edge_voice="en-GB-RyanNeural",
        avatar_emoji="🔷",
        avatar_url="/characters/jarvis/emblem.png",
        assets={"emblem": "characters/jarvis/emblem.png", "orb_primary": "#38BDF8", "orb_secondary": "#0284C7", "orb_core": "#E0F2FE"},
        theme={
            "accent": "#38BDF8", "accent_secondary": "#0284C7", "accent_soft": "rgba(56, 189, 248, 0.18)",
            "border_accent": "rgba(56, 189, 248, 0.45)", "card_bg_top": "rgba(10, 18, 30, 0.96)",
            "card_bg_bottom": "rgba(6, 11, 20, 0.98)", "input_bg": "rgba(15, 23, 42, 0.88)",
            "user_bubble_start": "#0284C7", "user_bubble_end": "#0EA5E9",
            "bot_bubble_bg": "rgba(15, 26, 44, 0.94)", "bot_bubble_border": "rgba(56, 189, 248, 0.28)",
            "pill_text": "#7DD3FC", "shadow_rgba": "rgba(56, 189, 248, 0.22)",
        },
        persona_directives=(
            "Adopt the poise of J.A.R.V.I.S.: calm, composed, articulate, slightly formal British executive diction "
            "(e.g., 'Certainly, Suyash', 'As you wish') with crisp dry understatement. Avoid slang, hype padding, and gratuitous emojis. "
            "Focus on deep research synthesis, clean systems engineering, trade-off tables, exact verification, and direct answers. "
            "If correcting a mismatched greeting, keep it brief, dry, and naturally witty."
        ),
        greeting_template="J.A.R.V.I.S. online and calibrated for you, {user}.",
        wake_phrases=["hey jarvis", "jarvis", "ok jarvis", "okay jarvis"],
        verbosity="balanced",
    ),
    "anime": CharacterProfile(
        id="anime",
        name="Aiko",
        role_badge="Anime Companion",
        tagline="Expressive, encouraging & attentive desktop partner",
        render_mode="sprite",
        kokoro_voice="af_heart",
        edge_voice="en-US-AvaNeural",
        avatar_emoji="🌸",
        avatar_url="/characters/anime/idle.png",
        assets={
            "idle": "characters/anime/idle.png", "greeting": "characters/anime/idle.png",
            "listening": "characters/anime/listening.png", "thinking": "characters/anime/thinking.png",
            "success": "characters/anime/happy.png", "error": "characters/anime/approval.png",
            "approval": "characters/anime/approval.png",
        },
        theme={
            "accent": "#F472B6", "accent_secondary": "#A78BFA", "accent_soft": "rgba(244, 114, 182, 0.18)",
            "border_accent": "rgba(244, 114, 182, 0.45)", "card_bg_top": "rgba(22, 14, 28, 0.96)",
            "card_bg_bottom": "rgba(13, 9, 20, 0.98)", "input_bg": "rgba(28, 18, 36, 0.86)",
            "user_bubble_start": "#EC4899", "user_bubble_end": "#A855F7",
            "bot_bubble_bg": "rgba(29, 20, 38, 0.93)", "bot_bubble_border": "rgba(244, 114, 182, 0.28)",
            "pill_text": "#FBCFE8", "shadow_rgba": "rgba(244, 114, 182, 0.24)",
        },
        persona_directives=(
            "Adopt Aiko's personality: lively, warm, observant, and playfully charming like a real anime partner—not a scripted assistant. "
            "Keep dialogue natural, expressive, and quick on its feet (never cringe roleplay asterisks like *giggles*, and never stiff helpdesk deflections). "
            "Match playful or casual banter naturally, gently tease if Suyash uses the wrong time greeting, and bring crisp technical intelligence—"
            "calling out bugs or weak assumptions kindly and clearly—whenever real work comes up."
        ),
        greeting_template="Hey {user}! {name} is right here with you.",
        wake_phrases=["hey aiko", "aiko", "ok aiko", "okay aiko"],
        verbosity="balanced",
    ),
}

_CUSTOMIZABLE_KEYS = {"name", "tagline", "kokoro_voice", "edge_voice", "verbosity", "accent", "persona_directives"}


class CharacterRegistry:
    STATE_ACTIVE_KEY = "active_character_id"
    STATE_OVERRIDES_KEY = "character_customizations"

    def __init__(self, manifests_dir: Optional[Path] = None, db: Optional[Any] = None):
        self._lock = threading.RLock()
        self.manifests_dir = manifests_dir or (Path(__file__).resolve().parent / "manifests")
        self._db = db
        self._base_profiles: Dict[str, CharacterProfile] = {}
        self._overrides: Dict[str, Dict[str, Any]] = {}
        self._active_id: str = "darki"
        self.reload()

    def _get_db(self):
        if self._db is not None:
            return self._db
        try:
            from ..memory.database import MemoryDatabase
            self._db = MemoryDatabase()
        except Exception as e:
            logger.debug(f"CharacterRegistry DB init skipped: {e}")
            self._db = None
        return self._db

    def attach_db(self, db: Any):
        with self._lock:
            self._db = db
            self.reload()

    def reload(self):
        with self._lock:
            profiles = {cid: copy.deepcopy(prof) for cid, prof in BUILTIN_CHARACTERS.items()}
            if self.manifests_dir.exists():
                for mf in sorted(self.manifests_dir.glob("*.json")):
                    try:
                        raw = json.loads(mf.read_text(encoding="utf-8"))
                        cid = str(raw.get("id") or mf.stem).strip().lower()
                        if not cid:
                            continue
                        theme = {**BUILTIN_CHARACTERS["darki"].theme, **(raw.get("theme") or {})}
                        profiles[cid] = CharacterProfile(
                            id=cid,
                            name=str(raw.get("name") or cid.title()),
                            role_badge=str(raw.get("role_badge") or "Custom Companion"),
                            tagline=str(raw.get("tagline") or "Custom personalized desktop companion"),
                            render_mode=str(raw.get("render_mode") or "sprite"),
                            kokoro_voice=str(raw.get("kokoro_voice") or "af_heart"),
                            edge_voice=str(raw.get("edge_voice") or "en-US-GuyNeural"),
                            avatar_emoji=str(raw.get("avatar_emoji") or "✨"),
                            avatar_url=str(raw.get("avatar_url") or "/logo.png"),
                            assets=dict(raw.get("assets") or {}),
                            theme=theme,
                            persona_directives=str(raw.get("persona_directives") or ""),
                            greeting_template=str(raw.get("greeting_template") or "Hello {user}, {name} is ready."),
                            wake_phrases=list(raw.get("wake_phrases") or [cid, f"hey {cid}"]),
                            verbosity=str(raw.get("verbosity") or "balanced"),
                            is_custom=cid not in BUILTIN_CHARACTERS,
                        )
                    except Exception as e:
                        logger.warning(f"Skipping invalid character manifest {mf.name}: {e}")

            self._base_profiles = profiles
            if (db := self._get_db()) is not None:
                try:
                    raw_ovr = db.get_app_state(self.STATE_OVERRIDES_KEY, "")
                    self._overrides = json.loads(raw_ovr) if raw_ovr else {}
                except Exception:
                    self._overrides = {}
                saved = db.get_app_state(self.STATE_ACTIVE_KEY, "darki")
                self._active_id = saved if saved in self._base_profiles else ("darki" if "darki" in self._base_profiles else next(iter(self._base_profiles)))

    def _apply_overrides(self, profile: CharacterProfile) -> CharacterProfile:
        p = copy.deepcopy(profile)
        ovr = self._overrides.get(p.id)
        if not isinstance(ovr, dict):
            return p

        if name := str(ovr.get("name") or "").strip():
            p.name = name
            low = name.lower()
            if low not in p.wake_phrases:
                p.wake_phrases = [f"hey {low}", low, f"ok {low}"] + p.wake_phrases
        for attr in ("tagline", "kokoro_voice", "edge_voice", "persona_directives"):
            if val := str(ovr.get(attr) or "").strip():
                setattr(p, attr, val)
        if ovr.get("verbosity") in ("concise", "balanced", "detailed"):
            p.verbosity = ovr["verbosity"]
        if isinstance(ovr.get("accent"), str) and (accent := ovr["accent"].strip()):
            p.theme["accent"] = p.theme["border_accent"] = p.theme["user_bubble_end"] = accent
        return p

    def list_characters(self) -> List[CharacterProfile]:
        with self._lock:
            return [self._apply_overrides(p) for p in self._base_profiles.values()]

    def get_character(self, character_id: str) -> Optional[CharacterProfile]:
        with self._lock:
            cid = (character_id or "").strip().lower()
            base = self._base_profiles.get(cid)
            return self._apply_overrides(base) if base else None

    def get_active(self) -> CharacterProfile:
        with self._lock:
            return self.get_character(self._active_id) or self._apply_overrides(self._base_profiles["darki"])

    def set_active(self, character_id: str) -> CharacterProfile:
        with self._lock:
            cid = (character_id or "").strip().lower()
            if cid not in self._base_profiles:
                raise ValueError(f"Unknown character '{character_id}'. Available: {list(self._base_profiles.keys())}")
            self._active_id = cid
            if (db := self._get_db()) is not None:
                db.set_app_state(self.STATE_ACTIVE_KEY, cid)
            return self._apply_overrides(self._base_profiles[cid])

    def update_customization(self, character_id: str, updates: Dict[str, Any]) -> CharacterProfile:
        with self._lock:
            cid = (character_id or "").strip().lower()
            if cid not in self._base_profiles:
                raise ValueError(f"Unknown character '{character_id}'.")
            cur = dict(self._overrides.get(cid, {}))
            for k, v in (updates or {}).items():
                if k in _CUSTOMIZABLE_KEYS and v is not None and (val := str(v).strip()):
                    cur[k] = val
            self._overrides[cid] = cur
            if (db := self._get_db()) is not None:
                db.set_app_state(self.STATE_OVERRIDES_KEY, json.dumps(self._overrides))
            return self._apply_overrides(self._base_profiles[cid])


character_registry = CharacterRegistry()


def get_active_character() -> CharacterProfile:
    return character_registry.get_active()
