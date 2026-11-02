"""
OrchestraAI — Local User Profile Memory (SQLite-Backed)
======================================================
Stores persistent user details and preferences locally and privately in SQLite.
Scans incoming messages to learn about the user over time.
"""

import re
import logging
from pathlib import Path
from typing import List, Optional
from .database import MemoryDatabase

logger = logging.getLogger("orchestra.memory.user_profile")

class UserProfileMemory:
    """Manages the user's profile facts dynamically using SQLite insights table."""

    def __init__(self, db: Optional[MemoryDatabase] = None, filepath: Optional[Path] = None):
        """Initialize SQLite user profile memory."""
        self.filepath = filepath
        if filepath:
            db_path = filepath.parent / (filepath.stem + "_memory.db")
            self.db = MemoryDatabase(db_path=db_path)
            self._write_legacy_json()
        else:
            self.db = db or MemoryDatabase()

    @property
    def _facts(self) -> List[str]:
        """Backward compatibility: retrieve all facts from the SQLite insights table as a list of strings."""
        rows = self.db.get_all_insights(limit=100)
        return [row['value'] for row in rows]

    def _write_legacy_json(self):
        """Writes legacy JSON file representation for test suite compatibility."""
        if self.filepath:
            import json
            try:
                self.filepath.parent.mkdir(parents=True, exist_ok=True)
                with open(self.filepath, "w", encoding="utf-8") as f:
                    json.dump({"facts": self._facts}, f, indent=2, ensure_ascii=False)
            except Exception:
                pass

    def _save(self):
        """Save method wrapper for test suites."""
        self._write_legacy_json()

    def extract_facts(self, text: str) -> List[str]:
        """
        Scan user prompt for statements like 'my name is X' or 'i prefer Y'
        and save them as permanent facts.
        """
        cleaned_text = text.strip().replace("\n", " ")
        new_facts = []

        # List of regex rules to match personal declarations
        rules = [
            (r"\bmy name is\b\s+([a-zA-Z0-9\s\-\_]{2,30})", "Personal Info", "name", "My name is {}"),
            (r"\b(?:i\s+)?prefer\b\s+([a-zA-Z0-9\s\-\_]{2,50})", "Preferences", "preference_{}", "I prefer {}"),
            (r"\b(?:use|play\s+on|watch\s+on)\s+(youtube|spotify|soundcloud|netflix)\b", "Preferences", "preferred_music", "User prefers {} for media"),
            (r"\b(?:use|open\s+in)\s+(edge|chrome|brave|firefox)\b", "Preferences", "preferred_browser", "User prefers {} as browser"),
            (r"\b(?:use|prefer)\s+(whatsapp\s+web|web\s+whatsapp|telegram\s+web)\b", "Preferences", "preferred_comm", "User prefers {} for messaging"),
            (r"\bmy\s+personal\s+email\s+is\b\s+([a-zA-Z0-9_\-\.]+@[a-zA-Z0-9_\-\.]+)", "Personal Info", "personal_email", "My personal email is {}"),
            (r"\bmy\s+(?:work|official)\s+email\s+is\b\s+([a-zA-Z0-9_\-\.]+@[a-zA-Z0-9_\-\.]+)", "Work Info", "work_email", "My official work email is {}"),
            (r"\b(?:use|put)\s+(?:my\s+)?personal\s+email\s+([a-zA-Z0-9_\-\.]+@[a-zA-Z0-9_\-\.]+)", "Personal Info", "personal_email", "My personal email is {}"),
            (r"\b(?:use|put)\s+(?:my\s+)?(?:work|official)\s+email\s+([a-zA-Z0-9_\-\.]+@[a-zA-Z0-9_\-\.]+)", "Work Info", "work_email", "My official work email is {}"),
            (r"\bmy\s+(?:phone|mobile|contact)(?:\s+number)?\s+is\b\s+([+0-9\s\-]{8,18})", "Personal Info", "phone", "My phone number is {}"),
            (r"\bmy\s+linkedin\s+is\b\s+([a-zA-Z0-9_\-\./:]+)", "Profiles", "linkedin", "My LinkedIn is {}"),
            (r"\bmy\s+github\s+is\b\s+([a-zA-Z0-9_\-\./:]+)", "Profiles", "github", "My GitHub is {}"),
            (r"\bmy\s+(?:zip|postal|pin)\s+code\s+is\b\s+([a-zA-Z0-9\s\-]{4,10})", "Personal Info", "postal_code", "My postal/pin code is {}"),
            (r"\bmy\s+address\s+is\b\s+([a-zA-Z0-9\s\-\,\.]{5,60})", "Personal Info", "address", "My address is {}"),
            (r"\bi am a\b\s+([a-zA-Z0-9\s\-\_]{2,40})", "Personal Info", "occupation", "I am a {}"),
            (r"\bi live in\b\s+([a-zA-Z0-9\s\-\_]{2,40})", "Personal Info", "location", "I live in {}"),
            (r"\bmy email is\b\s+([a-zA-Z0-9_\-\.]+@[a-zA-Z0-9_\-\.]+)", "Personal Info", "email", "My email is {}"),
            (r"\bi work at\b\s+([a-zA-Z0-9\s\-\_]{2,40})", "Personal Info", "company", "I work at {}"),
            (r"\bi use\b\s+([a-zA-Z0-9\s\-\_]{2,40})", "Preferences", "tool_{}", "I use {}"),
            # Direct short-form declarations (e.g. natural answers during conversational form-filling)
            (r"\b(?:personal(?:\s+email)?|private)(?:\s*[:=]\s*|\s+is\s+)([a-zA-Z0-9_\-\.]+@[a-zA-Z0-9_\-\.]+)", "Personal Info", "personal_email", "My personal email is {}"),
            (r"\b(?:work|official|office)(?:\s+email)?(?:\s*[:=]\s*|\s+is\s+)([a-zA-Z0-9_\-\.]+@[a-zA-Z0-9_\-\.]+)", "Work Info", "work_email", "My official work email is {}"),
            (r"\b(?:phone|mobile|contact)(?:\s*[:=]\s*|\s+is\s+)([+0-9\s\-]{8,18})", "Personal Info", "phone", "My phone number is {}"),
            (r"\b(?:pin|postal|zip)(?:\s*code)?(?:\s*[:=]\s*|\s+is\s+)([a-zA-Z0-9\s\-]{4,10})", "Personal Info", "postal_code", "My postal/pin code is {}"),
            (r"\b(?:linkedin|github)(?:\s*[:=]\s*|\s+is\s+)([a-zA-Z0-9_\-\./:]+)", "Profiles", "profile_{}", "My profile link is {}"),
            (r"\b(?:use|prefer|put)\s+(?:my\s+)?(personal|official|work)(?:\s+email)?\b", "Preferences", "preferred_form_email", "User prefers {} email for forms"),
        ]

        for pattern, category, key_template, template in rules:
            matches = re.finditer(pattern, cleaned_text, re.IGNORECASE)
            for match in matches:
                value = match.group(1).strip()
                value = re.sub(r"[\.\,\!\?\;\:]+$", "", value).strip()
                if value:
                    fact = template.format(value)
                    
                    # Generate a clean key
                    val_slug = re.sub(r'[^a-z0-9_]', '', value.lower().replace(" ", "_"))[:20]
                    key = key_template.format(val_slug) if "{}" in key_template else key_template
                    
                    # Save to SQLite only if not already saved
                    if fact not in self._facts:
                        self.db.add_or_update_insight(
                            category=category,
                            key=key,
                            value=fact,
                            importance=7
                        )
                        new_facts.append(fact)

        if new_facts:
            self._save()
        return new_facts

    def add_fact(self, fact: str, category: str = "User Profile"):
        """Manually add a fact to the profile."""
        key = re.sub(r'[^a-z0-9_]', '', fact.lower().replace(" ", "_"))[:30]
        self.db.add_or_update_insight(
            category=category,
            key=key,
            value=fact,
            importance=5
        )
        self._save()

    def get_all_preferences(self) -> List[str]:
        """Returns all user preference strings stored in SQLite for the action planner."""
        try:
            rows = self.db.get_all_insights(limit=100)
            return [
                r["value"] for r in rows
                if r.get("category", "").lower() in ("preferences", "user profile") or "prefer" in r.get("value", "").lower()
            ]
        except Exception:
            return []

    def get_system_context(self, query_text: Optional[str] = None) -> str:
        """Format saved facts to inject as context into LLM system prompts (RAG)."""
        if query_text:
            rows = self.db.get_relevant_insights(query_text)
        else:
            rows = self.db.get_all_insights(limit=15)
            
        if not rows:
            return ""

        facts_list = "\n".join(f"- {row['value']}" for row in rows)
        return (
            "\n\n--- USER PROFILE DETAILS (Extracted from chat context) ---\n"
            f"{facts_list}\n"
            "Use the details above to address the user by name or respect their stated preferences.\n"
            "--- End User Profile ---\n"
        )

    def get_profile(self) -> dict:
        """
        Extract structured dictionary of user attributes dynamically learned from conversation.
        Used by AgenticExecutor for automatic conversational form filling.
        """
        rows = self.db.get_all_insights(limit=100)
        profile = {
            "name": "Suyash",
            "personal_email": None,
            "work_email": None,
            "email": None,
            "phone": None,
            "linkedin": None,
            "github": None,
            "address": None,
            "postal_code": None,
            "location": None,
            "occupation": None,
            "preferred_form_email": None,
        }
        for r in rows:
            k = r.get("key", "").lower()
            val = r.get("value", "")
            if "personal_email" in k:
                m = re.search(r'([a-zA-Z0-9_\-\.]+@[a-zA-Z0-9_\-\.]+)', val)
                if m: profile["personal_email"] = m.group(1).strip()
            elif "work_email" in k:
                m = re.search(r'([a-zA-Z0-9_\-\.]+@[a-zA-Z0-9_\-\.]+)', val)
                if m: profile["work_email"] = m.group(1).strip()
            elif k == "email":
                m = re.search(r'([a-zA-Z0-9_\-\.]+@[a-zA-Z0-9_\-\.]+)', val)
                if m: profile["email"] = m.group(1).strip()
            elif "phone" in k:
                m = re.search(r'([+0-9\s\-]{8,18})', val)
                if m: profile["phone"] = m.group(1).strip()
            elif "postal_code" in k:
                profile["postal_code"] = val.replace("My postal/pin code is ", "").strip()
            elif "address" in k:
                profile["address"] = val.replace("My address is ", "").strip()
            elif "location" in k:
                profile["location"] = val.replace("I live in ", "").strip()
            elif "name" in k and "my name is " in val.lower():
                profile["name"] = val.lower().replace("my name is ", "").strip().title()
            elif "preferred_form_email" in k:
                profile["preferred_form_email"] = "personal" if "personal" in val.lower() else "work"

        # General email fallback
        if not profile["email"]:
            profile["email"] = profile["personal_email"] or profile["work_email"]
        return profile


# Alias for backward compatibility across modules
UserProfile = UserProfileMemory
