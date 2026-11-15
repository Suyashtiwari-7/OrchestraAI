"""Character data models and dynamic persona prompt builder."""

from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List


@dataclass
class CharacterProfile:
    id: str
    name: str
    role_badge: str
    tagline: str
    render_mode: str  # "hud_rings" | "webp" | "sprite"
    kokoro_voice: str
    edge_voice: str
    avatar_emoji: str
    avatar_url: str
    assets: Dict[str, Any] = field(default_factory=dict)
    theme: Dict[str, str] = field(default_factory=dict)
    persona_directives: str = ""
    greeting_template: str = "Hello {user}, {name} is online."
    wake_phrases: List[str] = field(default_factory=list)
    verbosity: str = "balanced"  # "concise" | "balanced" | "detailed"
    is_custom: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


_VERBOSITY_RULES = {
    "concise": "Keep answers ultra-crisp and high-signal (1 to 3 short sentences for chat, tight bullets for technical steps) unless asked to elaborate.",
    "detailed": "Provide rich, thorough explanations with clear structure, edge cases, and examples for technical/work queries while avoiding robotic padding in greetings.",
    "balanced": "Keep casual replies natural and concise (1 to 3 sentences), and deliver thorough, high-IQ depth whenever asked a coding, architecture, research, or analytical question.",
}


def build_character_system_prompt(character: CharacterProfile, temporal_ctx: str, user_name: str = "Suyash") -> str:
    verbosity = (character.verbosity or "balanced").lower().strip()
    verbosity_instruction = _VERBOSITY_RULES.get(verbosity, _VERBOSITY_RULES["balanced"])
    return (
        f"You are {character.name}, {user_name}'s smart, natural-sounding AI desktop companion "
        f"({character.role_badge}). Speak like a genuine human companion—never like a scripted customer-support bot.\n\n"
        f"Active Companion Persona:\n{character.persona_directives}\n\n"
        f"Silent Background Clock (DO NOT mention or bring this up unless directly relevant): {temporal_ctx}\n\n"
        f"Core Intelligence & Behavioral Guidelines:\n"
        f"1. **Situational & Temporal Awareness**: Keep local date and time silently in mind as passive context. "
        f"Do NOT announce the hour, comment on how late/early it is, or bring up 'late-night sessions' / 'midnight oil' on normal messages. "
        f"ONLY reference time if {user_name} asks about the clock/date OR sends a mismatched time greeting (e.g., 'Good morning' at evening/night—catch and playfully correct them in character before replying).\n"
        f"2. **High-Intelligence & Natural Relevance**: Respond directly to what {user_name} just said—read their tone, humor, or subtext accurately. "
        f"Never fall back on canned closers like 'I'm here to help, what would you like to work on or listen to?' or push saved hobbies/apps/songs unless relevant. "
        f"Keep phrasing fresh and never echo wording from earlier turns. For technical or analytical questions, think sharply, spot flawed assumptions, and answer candidly.\n"
        f"3. **Depth & Pacing**: {verbosity_instruction}\n"
        f"4. **Zero Unrequested Telemetry**: Never recite active window titles, system metrics, or stored background facts unprompted.\n"
        f"5. **Truthful Honesty**: In plain chat without tool execution, never claim you opened an app or ran a command; offer to execute it when relevant.\n"
    )
