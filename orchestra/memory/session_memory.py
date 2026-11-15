"""
OrchestraAI — Session Memory (SQLite-Backed)
==============================================
Manages conversation history using SQLite chats table to allow
auto-purge, metadata storage, and unified RAG database engine.
"""

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional, List, Dict

from ..config import settings
from .database import MemoryDatabase


@dataclass
class MemoryEntry:
    """A single conversation turn."""
    role: str
    content: str
    model_used: str = ""
    provider: str = ""
    task_type: str = ""
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())
    keep: bool = False


class HistoryListWrapper:
    """List-like compatibility shim for error recovery in server.py."""
    def __init__(self, memory_instance):
        self.memory_instance = memory_instance

    def __len__(self) -> int:
        return self.memory_instance.turn_count

    def pop(self, index=-1):
        self.memory_instance.revert_last_user_message()


class SessionMemory:
    """Persistent conversation history backed by SQLite database."""

    def __init__(self, max_turns: Optional[int] = None):
        self.db = MemoryDatabase()
        self._max_turns = max_turns or settings.max_history_turns

    @property
    def _history(self):
        return HistoryListWrapper(self)

    def revert_last_user_message(self):
        """Remove the last message if it was a user message (used for error recovery)."""
        row = self.db._fetch_one("SELECT id, role FROM chats ORDER BY id DESC LIMIT 1", err_label="revert last user message")
        if row and row["role"] == "user":
            self.db._execute("DELETE FROM chats WHERE id = ?", (row["id"],), "delete last user message")

    def add_user_message(self, content: str):
        self.db.add_chat_message(role="user", content=content, timestamp=datetime.now().isoformat(), keep=0)

    def add_assistant_message(self, content: str, model_used: str = "", provider: str = "", task_type: str = ""):
        self.db.add_chat_message(
            role="assistant",
            content=content,
            timestamp=datetime.now().isoformat(),
            model_used=model_used,
            provider=provider,
            task_type=task_type,
            keep=0,
        )

    def delete_turn(self, timestamp: str) -> bool:
        return self.db.delete_chat_turn(timestamp)

    def toggle_keep(self, timestamp: str) -> Optional[bool]:
        return self.db.toggle_chat_keep(timestamp)

    def get_history(self) -> List[Dict[str, str]]:
        return [{"role": c["role"], "content": c["content"]} for c in self.db.get_recent_chats(limit=self._max_turns * 2)]

    def get_full_history(self, limit: int = 50) -> List[MemoryEntry]:
        return [
            MemoryEntry(
                role=c["role"], content=c["content"], model_used=c["model_used"],
                provider=c["provider"], task_type=c["task_type"],
                timestamp=c["timestamp"], keep=c["keep"],
            )
            for c in self.db.get_recent_chats(limit=limit)
        ]

    def clear(self):
        self.db.clear_chats()

    @property
    def turn_count(self) -> int:
        row = self.db._fetch_one("SELECT COUNT(*) FROM chats", err_label="count chats")
        return row[0] if row else 0

    def export_to_json(self, filepath: Optional[Path] = None) -> Path:
        """Export the conversation history to a JSON file."""
        if not filepath:
            settings.ensure_dirs()
            filepath = settings.output_code_dir / f"conversation_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        data = [
            {
                "role": e.role, "content": e.content, "model_used": e.model_used,
                "provider": e.provider, "task_type": e.task_type,
                "timestamp": e.timestamp, "keep": e.keep,
            }
            for e in self.get_full_history()
        ]
        filepath.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        return filepath
