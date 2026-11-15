"""
OrchestraAI — Local User Profile Memory (SQLite-Backed)
======================================================
Stores persistent user details and preferences locally and privately in SQLite.
Scans incoming messages to learn about the user over time.
"""

import re
import json
import logging
from pathlib import Path
from typing import List, Optional
from .database import MemoryDatabase

logger = logging.getLogger("orchestra.memory.user_profile")

_EMAIL_RE = r"([a-zA-Z0-9_\-\.]+@[a-zA-Z0-9_\-\.]+)"

_EXTRACTION_RULES = (
    (r"\bmy name is\b\s+([a-zA-Z0-9\s\-\_]{2,30})", "Personal Info", "name", "My name is {}"),
    (r"\b(?:i\s+)?prefer\b\s+([a-zA-Z0-9\s\-\_]{2,50})", "Preferences", "preference_{}", "I prefer {}"),
    (r"\b(?:use|play\s+on|watch\s+on)\s+(youtube|spotify|soundcloud|netflix)\b", "Preferences", "preferred_music", "User prefers {} for media"),
    (r"\b(?:use|open\s+in)\s+(edge|chrome|brave|firefox)\b", "Preferences", "preferred_browser", "User prefers {} as browser"),
    (r"\b(?:use|prefer)\s+(whatsapp\s+web|web\s+whatsapp|telegram\s+web)\b", "Preferences", "preferred_comm", "User prefers {} for messaging"),
    (rf"\bmy\s+personal\s+email\s+is\b\s+{_EMAIL_RE}", "Personal Info", "personal_email", "My personal email is {}"),
    (rf"\bmy\s+(?:work|official)\s+email\s+is\b\s+{_EMAIL_RE}", "Work Info", "work_email", "My official work email is {}"),
    (rf"\b(?:use|put)\s+(?:my\s+)?personal\s+email\s+{_EMAIL_RE}", "Personal Info", "personal_email", "My personal email is {}"),
    (rf"\b(?:use|put)\s+(?:my\s+)?(?:work|official)\s+email\s+{_EMAIL_RE}", "Work Info", "work_email", "My official work email is {}"),
    (r"\bmy\s+(?:phone|mobile|contact)(?:\s+number)?\s+is\b\s+([+0-9\s\-]{8,18})", "Personal Info", "phone", "My phone number is {}"),
    (r"\b(?:my\s+)?linkedin(?:\s*[:=]\s*|\s+is\s+)([a-zA-Z0-9_\-\./:@]+)", "Profiles", "linkedin", "My LinkedIn is {}"),
    (r"\b(?:my\s+)?github(?:\s*[:=]\s*|\s+is\s+)([a-zA-Z0-9_\-\./:@]+)", "Profiles", "github", "My GitHub is {}"),
    (r"\b(?:my\s+)?(?:zip|postal|pin)(?:\s*code)?(?:\s*[:=]\s*|\s+is\s+)([a-zA-Z0-9\s\-]{4,10})", "Personal Info", "postal_code", "My postal/pin code is {}"),
    (r"\bmy\s+address\s+is\b\s+([a-zA-Z0-9\s\-\,\.]{5,60})", "Personal Info", "address", "My address is {}"),
    (r"\bi am a\b\s+([a-zA-Z0-9\s\-\_]{2,40})", "Personal Info", "occupation", "I am a {}"),
    (r"\bi live in\b\s+([a-zA-Z0-9\s\-\_]{2,40})", "Personal Info", "location", "I live in {}"),
    (rf"\bmy email is\b\s+{_EMAIL_RE}", "Personal Info", "email", "My email is {}"),
    (r"\bi work at\b\s+([a-zA-Z0-9\s\-\_]{2,40})", "Personal Info", "company", "I work at {}"),
    (r"\bi use\b\s+([a-zA-Z0-9\s\-\_]{2,40})", "Preferences", "tool_{}", "I use {}"),
    (rf"\b(?:personal(?:\s+email)?|private)(?:\s*[:=]\s*|\s+is\s+){_EMAIL_RE}", "Personal Info", "personal_email", "My personal email is {}"),
    (rf"\b(?:work|official|office)(?:\s+email)?(?:\s*[:=]\s*|\s+is\s+){_EMAIL_RE}", "Work Info", "work_email", "My official work email is {}"),
    (r"\b(?:phone|mobile|contact)(?:\s*[:=]\s*|\s+is\s+)([+0-9\s\-]{8,18})", "Personal Info", "phone", "My phone number is {}"),
    (r"\b(?:use|prefer|put)\s+(?:my\s+)?(personal|official|work)(?:\s+email)?\b", "Preferences", "preferred_form_email", "User prefers {} email for forms"),
)


def _strip_prefix(val: str, prefix: str) -> str:
    return val[len(prefix):].strip() if val.lower().startswith(prefix.lower()) else val.strip()


class UserProfileMemory:
    """Manages the user's profile facts dynamically using SQLite insights table."""

    def __init__(self, db: Optional[MemoryDatabase] = None, filepath: Optional[Path] = None):
        """Initialize SQLite user profile memory."""
        self.filepath = filepath
        if filepath:
            self.db = MemoryDatabase(db_path=filepath.parent / (filepath.stem + "_memory.db"))
            self._write_legacy_json()
        else:
            self.db = db or MemoryDatabase()

    @property
    def _facts(self) -> List[str]:
        """Backward compatibility: retrieve all facts from the SQLite insights table as strings."""
        return [row["value"] for row in self.db.get_all_insights(limit=100)]

    def _write_legacy_json(self):
        """Writes legacy JSON file representation for test suite compatibility."""
        if not self.filepath:
            return
        try:
            self.filepath.parent.mkdir(parents=True, exist_ok=True)
            with open(self.filepath, "w", encoding="utf-8") as f:
                json.dump({"facts": self._facts}, f, indent=2, ensure_ascii=False)
        except Exception:
            pass

    def _save(self):
        self._write_legacy_json()

    def extract_facts(self, text: str) -> List[str]:
        """Scan user prompt for personal declarations and save them as permanent facts."""
        cleaned_text = text.strip().replace("\n", " ")
        existing = set(self._facts)
        new_facts: List[str] = []

        for pattern, category, key_template, template in _EXTRACTION_RULES:
            for match in re.finditer(pattern, cleaned_text, re.IGNORECASE):
                value = re.sub(r"[\.\,\!\?\;\:]+$", "", match.group(1).strip()).strip()
                if not value:
                    continue
                fact = template.format(value)
                if fact in existing:
                    continue
                val_slug = re.sub(r"[^a-z0-9_]", "", value.lower().replace(" ", "_"))[:20]
                key = key_template.format(val_slug) if "{}" in key_template else key_template
                self.db.add_or_update_insight(category=category, key=key, value=fact, importance=7)
                existing.add(fact)
                new_facts.append(fact)

        if new_facts:
            self._save()
        return new_facts

    def add_fact(self, fact: str, category: str = "User Profile"):
        """Manually add a fact to the profile."""
        key = re.sub(r"[^a-z0-9_]", "", fact.lower().replace(" ", "_"))[:30]
        self.db.add_or_update_insight(category=category, key=key, value=fact, importance=5)
        self._save()

    def remove_fact(self, fact: str) -> bool:
        """Remove a stored fact string from persistent SQLite storage."""
        removed = self.db.delete_insight_by_value(fact)
        if removed:
            self._save()
        return removed > 0

    def get_all_preferences(self) -> List[str]:
        """Return all user preference strings stored in SQLite for the action planner."""
        try:
            return [
                r["value"] for r in self.db.get_all_insights(limit=100)
                if r.get("category", "").lower() in ("preferences", "user profile") or "prefer" in r.get("value", "").lower()
            ]
        except Exception:
            return []

    def get_system_context(self, query_text: Optional[str] = None) -> str:
        """Format saved facts to inject as context into LLM system prompts (RAG)."""
        rows = self.db.get_relevant_insights(query_text) if query_text else self.db.get_all_insights(limit=15)
        if not rows:
            return ""
        facts_list = "\n".join(f"- {row['value']}" for row in rows)
        return (
            "\n\n--- USER PROFILE DETAILS (Silent background reference only) ---\n"
            f"{facts_list}\n"
            "Use these details ONLY when directly relevant to the user's request; never volunteer personal facts, music tastes, or browser preferences unprompted.\n"
            "--- End User Profile ---\n"
        )

    def get_profile(self) -> dict:
        """Extract structured dictionary of user attributes dynamically learned from conversation."""
        profile = {
            "name": "Suyash", "personal_email": None, "work_email": None, "email": None,
            "phone": None, "linkedin": None, "github": None, "address": None,
            "postal_code": None, "location": None, "occupation": None, "preferred_form_email": None,
        }
        email_pattern = re.compile(_EMAIL_RE)
        for r in self.db.get_all_insights(limit=100):
            k = r.get("key", "").lower()
            val = r.get("value", "")
            if "personal_email" in k:
                if m := email_pattern.search(val):
                    profile["personal_email"] = m.group(1).strip()
            elif "work_email" in k:
                if m := email_pattern.search(val):
                    profile["work_email"] = m.group(1).strip()
            elif k == "email":
                if m := email_pattern.search(val):
                    profile["email"] = m.group(1).strip()
            elif "phone" in k:
                if m := re.search(r"([+0-9\s\-]{8,18})", val):
                    profile["phone"] = m.group(1).strip()
            elif "postal_code" in k:
                profile["postal_code"] = _strip_prefix(val, "My postal/pin code is ")
            elif "address" in k:
                profile["address"] = _strip_prefix(val, "My address is ")
            elif "location" in k:
                profile["location"] = _strip_prefix(val, "I live in ")
            elif "occupation" in k:
                profile["occupation"] = _strip_prefix(val, "I am a ")
            elif "linkedin" in k or "linkedin.com" in val.lower():
                profile["linkedin"] = _strip_prefix(_strip_prefix(val, "My LinkedIn is "), "My profile link is ")
            elif "github" in k or "github.com" in val.lower():
                profile["github"] = _strip_prefix(_strip_prefix(val, "My GitHub is "), "My profile link is ")
            elif "name" in k and val.lower().startswith("my name is "):
                profile["name"] = _strip_prefix(val, "My name is ").title()
            elif "preferred_form_email" in k:
                profile["preferred_form_email"] = "personal" if "personal" in val.lower() else "work"

        if not profile["email"]:
            profile["email"] = profile["personal_email"] or profile["work_email"]
        return profile


UserProfile = UserProfileMemory
