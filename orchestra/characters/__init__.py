"""
OrchestraAI — Characters Package
"""

from .models import CharacterProfile, build_character_system_prompt
from .registry import (
    BUILTIN_CHARACTERS,
    CharacterRegistry,
    character_registry,
    get_active_character,
)

__all__ = [
    "BUILTIN_CHARACTERS",
    "CharacterProfile",
    "CharacterRegistry",
    "character_registry",
    "get_active_character",
    "build_character_system_prompt",
]

