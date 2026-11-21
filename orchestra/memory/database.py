"""
OrchestraAI — SQLite Database Memory Engine
============================================
Manages local SQLite database for conversation storage, auto-purging,
connected graph relationships, assistant state, and dynamic RAG insights.
"""

import re
import time
import sqlite3
import logging
import threading
import contextlib
from pathlib import Path
from typing import List, Dict, Any, Optional
from ..config import settings
from .vector_engine import VectorMemoryEngine

logger = logging.getLogger("orchestra.memory.database")

_UPSERT_INSIGHT_SQL = """
    INSERT INTO insights (category, key, value, importance, updated_at)
    VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
    ON CONFLICT(category, key) DO UPDATE SET
        value = excluded.value,
        importance = excluded.importance,
        updated_at = CURRENT_TIMESTAMP
"""

_SCHEMA_STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS chats (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        timestamp TEXT NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL,
        model_used TEXT DEFAULT '', provider TEXT DEFAULT '', task_type TEXT DEFAULT '',
        keep INTEGER DEFAULT 0, processed_for_insights INTEGER DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS insights (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        category TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,
        importance INTEGER DEFAULT 5, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(category, key)
    )""",
    """CREATE TABLE IF NOT EXISTS relationships (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        source TEXT NOT NULL, relation TEXT NOT NULL, target TEXT NOT NULL,
        details TEXT DEFAULT '', updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(source, relation, target)
    )""",
    """CREATE TABLE IF NOT EXISTS vips (
        name TEXT PRIMARY KEY, relationship TEXT NOT NULL,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS muted_groups (
        group_name TEXT PRIMARY KEY, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS reminders (
        id TEXT PRIMARY KEY, title TEXT NOT NULL, target_timestamp REAL NOT NULL,
        message TEXT NOT NULL, spoken_text TEXT NOT NULL, source_event TEXT DEFAULT '',
        fired INTEGER DEFAULT 0, created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS app_state (
        key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS habit_rules (
        key TEXT PRIMARY KEY, action TEXT NOT NULL, target TEXT NOT NULL,
        preference TEXT NOT NULL, rejection_count INTEGER DEFAULT 1,
        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
    )""",
)

_SYNONYM_MAP = {
    "machine": ("laptop", "pc", "ideapad", "computer", "system"),
    "laptop": ("machine", "pc", "ideapad", "computer"),
    "friend": ("buddy", "pal", "yash", "rahul", "mate"),
    "college": ("university", "assignment", "project", "campus", "exam"),
    "job": ("interview", "resume", "company", "career", "salary", "ctc"),
}

_STOP_WORDS = frozenset({
    "what", "where", "when", "which", "your", "that", "this", "there",
    "their", "about", "write", "print", "explain", "code", "script",
    "create", "open", "file", "make", "tell",
})


class MemoryDatabase:
    """Manages SQLite connection, schema, and queries for DARKI."""

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = db_path or settings.project_root / "output" / "darki_memory.db"
        self.vector_engine = VectorMemoryEngine(dimension=256)
        self._db_lock = threading.RLock()
        self._init_db()

    @contextlib.contextmanager
    def _get_connection(self):
        """Get a thread-safe connection to the SQLite database."""
        with self._db_lock:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self.db_path), timeout=30.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA busy_timeout=5000;")
            try:
                yield conn
            finally:
                conn.close()

    def _execute(self, sql: str, params: tuple | list = (), err_label: str = "DB write") -> int:
        with self._get_connection() as conn:
            try:
                cur = conn.execute(sql, params)
                conn.commit()
                return cur.rowcount
            except Exception as e:
                logger.error(f"[!] {err_label} failed: {e}")
                return -1

    def _fetch_all(self, sql: str, params: tuple | list = (), err_label: str = "DB read") -> List[sqlite3.Row]:
        with self._get_connection() as conn:
            try:
                return conn.execute(sql, params).fetchall()
            except Exception as e:
                logger.error(f"[!] {err_label} failed: {e}")
                return []

    def _fetch_one(self, sql: str, params: tuple | list = (), err_label: str = "DB read") -> Optional[sqlite3.Row]:
        with self._get_connection() as conn:
            try:
                return conn.execute(sql, params).fetchone()
            except Exception as e:
                logger.error(f"[!] {err_label} failed: {e}")
                return None

    def _init_db(self):
        """Initialize database tables, configure WAL mode once, and purge expired rows."""
        with self._get_connection() as conn:
            try:
                conn.execute("PRAGMA journal_mode=WAL;")
                conn.execute("PRAGMA synchronous=NORMAL;")
                for stmt in _SCHEMA_STATEMENTS:
                    conn.execute(stmt)
                try:
                    conn.execute("ALTER TABLE chats ADD COLUMN processed_for_insights INTEGER DEFAULT 0")
                except sqlite3.OperationalError:
                    pass
                conn.commit()
                logger.info("[+] SQLite database schema verified with connected memory graph and assistant tables.")
            except Exception as e:
                logger.error(f"[!] Database initialization failed: {e}")
                return

        self.purge_old_history(days=30)
        self.purge_old_reminders(days=7, max_records=100)

    def add_relationship(self, source: str, relation: str, target: str, details: str = ""):
        """Add or update an entity relationship in the connected memory graph."""
        rc = self._execute(
            """INSERT INTO relationships (source, relation, target, details, updated_at)
               VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
               ON CONFLICT(source, relation, target) DO UPDATE SET
                   details = excluded.details, updated_at = CURRENT_TIMESTAMP""",
            (source.strip().lower(), relation.strip().lower(), target.strip().lower(), details.strip()),
            "add graph relationship",
        )
        if rc >= 0:
            logger.info(f"[Graph] Connected: ({source}) -> [{relation}] -> ({target})")

    def query_connected_graph(self, entity: str, depth: int = 2) -> List[Dict[str, str]]:
        """Traverse the connected memory graph starting from an entity up to N hops."""
        connections: List[Dict[str, str]] = []
        visited = set()
        to_visit = [entity.strip().lower()]

        with self._get_connection() as conn:
            for _ in range(depth):
                if not to_visit:
                    break
                current_nodes, to_visit = to_visit, []
                for node in current_nodes:
                    if node in visited:
                        continue
                    visited.add(node)
                    try:
                        rows = conn.execute(
                            "SELECT source, relation, target, details FROM relationships WHERE source = ? OR target = ?",
                            (node, node),
                        ).fetchall()
                        for r in rows:
                            src, rel, tgt = r["source"], r["relation"], r["target"]
                            connections.append({"source": src, "relation": rel, "target": tgt, "details": r["details"]})
                            other = tgt if src == node else src
                            if other not in visited:
                                to_visit.append(other)
                    except Exception as e:
                        logger.error(f"[!] Graph query error: {e}")
        return connections

    def purge_old_history(self, days: int = 30):
        """Auto-deletes raw chat logs older than the specified number of days, unless kept."""
        deleted = self._execute(
            "DELETE FROM chats WHERE datetime(timestamp) < datetime('now', ?) AND keep = 0",
            (f"-{days} days",),
            "purge old history",
        )
        if deleted > 0:
            logger.info(f"[+] Purged {deleted} old chat log entries older than {days} days.")

    def add_chat_message(self, role: str, content: str, timestamp: str, model_used: str = "", provider: str = "", task_type: str = "", keep: int = 0):
        """Add a chat message (user or assistant) with metadata to the database."""
        self._execute(
            "INSERT INTO chats (timestamp, role, content, model_used, provider, task_type, keep) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (timestamp, role, content, model_used, provider, task_type, keep),
            "save chat message",
        )

    def get_recent_chats(self, limit: int = 20) -> List[Dict[str, Any]]:
        """Retrieve recent chats for context window memory."""
        rows = self._fetch_all(
            "SELECT timestamp, role, content, model_used, provider, task_type, keep FROM chats ORDER BY id DESC LIMIT ?",
            (limit,),
            "load chat memory",
        )
        return [
            {
                "timestamp": r["timestamp"], "role": r["role"], "content": r["content"],
                "model_used": r["model_used"], "provider": r["provider"],
                "task_type": r["task_type"], "keep": bool(r["keep"]),
            }
            for r in reversed(rows)
        ]

    def add_or_update_insight(self, category: str, key: str, value: str, importance: int = 5):
        """Insert a new insight or update an existing one under a category/key."""
        if self._execute(_UPSERT_INSIGHT_SQL, (category.strip(), key.strip(), value.strip(), importance), "save insight") >= 0:
            logger.info(f"[+] Insight saved/updated: [{category}] {key} -> {value}")

    def delete_insight_by_value(self, value: str) -> int:
        """Delete insight entries matching the given exact value string."""
        return max(0, self._execute("DELETE FROM insights WHERE value = ?", (value.strip(),), "delete insight"))

    def get_all_insights(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Retrieve all saved insights sorted by importance, category, and key."""
        rows = self._fetch_all(
            "SELECT category, key, value, importance FROM insights ORDER BY importance DESC, category, key LIMIT ?",
            (limit,),
            "read insights",
        )
        return [{"category": r["category"], "key": r["key"], "value": r["value"], "importance": r["importance"]} for r in rows]

    def save_insights_batch(self, insights: List[Dict[str, Any]]):
        """Save a batch of extracted user insights with ON CONFLICT UPDATE."""
        rows = [
            (item.get("category", "GENERAL").strip(), item.get("key", "").strip().lower(), item.get("value", "").strip(), int(item.get("importance", 5)))
            for item in (insights or [])
            if item.get("key", "").strip() and item.get("value", "").strip()
        ]
        if not rows:
            return
        with self._get_connection() as conn:
            try:
                conn.executemany(_UPSERT_INSIGHT_SQL, rows)
                conn.commit()
                logger.info(f"[+] Saved/Updated batch of {len(rows)} user profile insights.")
            except Exception as e:
                logger.error(f"[!] Error saving insights batch: {e}")

    def get_relevant_insights(self, query_text: str) -> List[Dict[str, Any]]:
        """Query insights and connected graph using Hybrid Semantic Vector + Graph + Keyword RAG."""
        if not query_text or not query_text.strip():
            return self.get_all_insights(limit=10)

        all_insights = self.get_all_insights(limit=100)
        seen_keys = set()
        results: List[Dict[str, Any]] = []

        def _append_unique(cat: str, key: str, val: str, imp: int, extra: Optional[Dict[str, Any]] = None):
            ukey = (cat, key, val)
            if ukey not in seen_keys:
                seen_keys.add(ukey)
                results.append(extra if extra is not None else {"category": cat, "key": key, "value": val, "importance": imp})

        if all_insights:
            for vm in self.vector_engine.search(query=query_text, corpus=all_insights, text_key="value", top_k=10, threshold=0.22):
                _append_unique(vm.get("category", ""), vm.get("key", ""), vm.get("value", ""), vm.get("importance", 5), vm)

        keywords = [w for w in re.findall(r'\b\w{3,20}\b', query_text.lower()) if w not in _STOP_WORDS]
        expanded = set(keywords)
        for kw in keywords:
            expanded.update(_SYNONYM_MAP.get(kw, ()))

        if expanded:
            clauses, params = [], []
            for kw in expanded:
                clauses.append("value LIKE ? OR key LIKE ? OR category LIKE ?")
                like = f"%{kw}%"
                params.extend((like, like, like))
            sql = f"SELECT category, key, value, importance FROM insights WHERE {' OR '.join(clauses)} ORDER BY importance DESC LIMIT 15"
            for r in self._fetch_all(sql, params, "search insights"):
                _append_unique(r["category"], r["key"], r["value"], r["importance"])

        for kw in keywords:
            for gf in self.query_connected_graph(kw, depth=2):
                fact_str = f"({gf['source'].title()}) is {gf['relation']} ({gf['target'].title()}) {gf['details']}".strip()
                _append_unique("CONNECTED_GRAPH", f"{gf['source']}_{gf['relation']}", fact_str, 8)

        return results if (query_text and query_text.strip()) else self.get_all_insights(limit=10)

    def delete_chat_turn(self, timestamp: str) -> bool:
        """Delete a user chat message and its corresponding assistant response by timestamp."""
        with self._get_connection() as conn:
            try:
                row = conn.execute("SELECT id FROM chats WHERE role = 'user' AND timestamp = ?", (timestamp,)).fetchone()
                if not row:
                    return False
                uid = row["id"]
                conn.execute("DELETE FROM chats WHERE id = ?", (uid,))
                conn.execute("DELETE FROM chats WHERE id = (SELECT id FROM chats WHERE id > ? AND role = 'assistant' ORDER BY id ASC LIMIT 1)", (uid,))
                conn.commit()
                return True
            except Exception as e:
                logger.error(f"[!] Error deleting chat turn: {e}")
                return False

    def toggle_chat_keep(self, timestamp: str) -> Optional[bool]:
        """Toggle the keep status for a user message and its corresponding assistant response."""
        with self._get_connection() as conn:
            try:
                row = conn.execute("SELECT id, keep FROM chats WHERE role = 'user' AND timestamp = ?", (timestamp,)).fetchone()
                if not row:
                    return None
                uid = row["id"]
                new_keep = 0 if row["keep"] else 1
                conn.execute(
                    "UPDATE chats SET keep = ? WHERE id = ? OR id = (SELECT id FROM chats WHERE id > ? AND role = 'assistant' ORDER BY id ASC LIMIT 1)",
                    (new_keep, uid, uid),
                )
                conn.commit()
                return bool(new_keep)
            except Exception as e:
                logger.error(f"[!] Error toggling keep status: {e}")
                return None

    def clear_chats(self):
        """Clear all records from the chats table."""
        self._execute("DELETE FROM chats", err_label="clear chats")

    def get_unprocessed_messages(self, limit: int = 20) -> List[Dict[str, Any]]:
        """Get user-assistant message pairs that haven't been processed for insights yet."""
        rows = self._fetch_all(
            "SELECT id, role, content FROM chats WHERE processed_for_insights = 0 ORDER BY id ASC LIMIT ?",
            (limit,),
            "get unprocessed messages",
        )
        return [{"id": r["id"], "role": r["role"], "content": r["content"]} for r in rows]

    def mark_messages_processed(self, ids: List[int]):
        """Mark a batch of message IDs as processed for insights."""
        if not ids:
            return
        placeholders = ",".join("?" for _ in ids)
        if self._execute(f"UPDATE chats SET processed_for_insights = 1 WHERE id IN ({placeholders})", list(ids), "mark messages processed") >= 0:
            logger.info(f"[+] Marked {len(ids)} messages as processed for insights.")

    def get_storage_usage(self) -> Dict[str, Any]:
        """Calculate SQLite storage footprint and record statistics."""
        size_kb = 0.0
        if self.db_path.exists():
            try:
                size_kb = round(self.db_path.stat().st_size / 1024.0, 2)
            except Exception:
                pass
        tables = ("chats", "insights", "relationships", "vips", "muted_groups", "reminders")
        counts = {tbl: 0 for tbl in tables}
        with self._get_connection() as conn:
            for tbl in tables:
                try:
                    counts[tbl] = conn.execute(f"SELECT COUNT(*) AS cnt FROM {tbl}").fetchone()["cnt"]
                except Exception:
                    pass
        return {
            "db_path": str(self.db_path),
            "size_kb": size_kb,
            "size_mb": round(size_kb / 1024.0, 3),
            "record_counts": counts,
            "status": "Healthy (Compact SQLite)" if size_kb < 50000 else "Needs Purge",
        }

    def set_app_state(self, key: str, value: str):
        """Set a persistent application state key-value string."""
        self._execute(
            """INSERT INTO app_state (key, value, updated_at) VALUES (?, ?, CURRENT_TIMESTAMP)
               ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = CURRENT_TIMESTAMP""",
            (key.strip(), str(value).strip()),
            f"set app_state {key}",
        )

    def get_app_state(self, key: str, default: Optional[str] = None) -> Optional[str]:
        """Get a persistent application state value."""
        row = self._fetch_one("SELECT value FROM app_state WHERE key = ?", (key.strip(),), f"get app_state {key}")
        return row["value"] if row else default

    def save_vip(self, name: str, relationship: str = "VIP"):
        """Save or update a VIP contact with auto-capping at 200."""
        with self._get_connection() as conn:
            try:
                conn.execute(
                    """INSERT INTO vips (name, relationship, updated_at) VALUES (?, ?, CURRENT_TIMESTAMP)
                       ON CONFLICT(name) DO UPDATE SET relationship = excluded.relationship, updated_at = CURRENT_TIMESTAMP""",
                    (name.lower().strip(), relationship.strip()),
                )
                conn.execute("DELETE FROM vips WHERE name NOT IN (SELECT name FROM vips ORDER BY updated_at DESC LIMIT 200)")
                conn.commit()
            except Exception as e:
                logger.error(f"[!] Error saving VIP {name}: {e}")

    def remove_vip(self, name: str):
        """Remove a VIP contact."""
        self._execute("DELETE FROM vips WHERE name = ?", (name.lower().strip(),), f"remove VIP {name}")

    def get_vips(self) -> Dict[str, str]:
        """Fetch all stored VIP contacts."""
        return {r["name"]: r["relationship"] for r in self._fetch_all("SELECT name, relationship FROM vips", err_label="load VIPs")}

    def save_muted_group(self, group_name: str):
        """Save a muted group chat with auto-capping at 100."""
        with self._get_connection() as conn:
            try:
                conn.execute(
                    "INSERT INTO muted_groups (group_name, updated_at) VALUES (?, CURRENT_TIMESTAMP) ON CONFLICT(group_name) DO UPDATE SET updated_at = CURRENT_TIMESTAMP",
                    (group_name.lower().strip(),),
                )
                conn.execute("DELETE FROM muted_groups WHERE group_name NOT IN (SELECT group_name FROM muted_groups ORDER BY updated_at DESC LIMIT 100)")
                conn.commit()
            except Exception as e:
                logger.error(f"[!] Error saving muted group {group_name}: {e}")

    def remove_muted_group(self, group_name: str):
        """Remove a group chat from muted list."""
        self._execute("DELETE FROM muted_groups WHERE group_name = ?", (group_name.lower().strip(),), f"remove muted group {group_name}")

    def get_muted_groups(self) -> List[str]:
        """Fetch all muted group chat names."""
        return [r["group_name"] for r in self._fetch_all("SELECT group_name FROM muted_groups", err_label="load muted groups")]

    def save_reminder(
        self,
        reminder_id: str,
        title: str,
        target_timestamp: float,
        message: str,
        spoken_text: str,
        source_event: Optional[str] = None,
        fired: bool = False,
    ):
        """Save or update a scheduled reminder."""
        self._execute(
            """INSERT INTO reminders (id, title, target_timestamp, message, spoken_text, source_event, fired, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
               ON CONFLICT(id) DO UPDATE SET
                   title = excluded.title, target_timestamp = excluded.target_timestamp,
                   message = excluded.message, spoken_text = excluded.spoken_text,
                   source_event = excluded.source_event, fired = excluded.fired""",
            (reminder_id, title, float(target_timestamp), message, spoken_text, source_event or "", 1 if fired else 0),
            f"save reminder {reminder_id}",
        )

    def mark_reminder_fired(self, reminder_id: str):
        """Mark a reminder as fired in persistent storage."""
        self._execute("UPDATE reminders SET fired = 1 WHERE id = ?", (reminder_id,), f"mark reminder fired {reminder_id}")

    def get_reminders(self, include_fired: bool = True) -> List[Dict[str, Any]]:
        """Fetch all reminders ordered by target timestamp."""
        where = "" if include_fired else " WHERE fired = 0"
        rows = self._fetch_all(f"SELECT * FROM reminders{where} ORDER BY target_timestamp ASC", err_label="load reminders")
        return [
            {
                "id": r["id"], "title": r["title"], "target_timestamp": float(r["target_timestamp"]),
                "message": r["message"], "spoken_text": r["spoken_text"],
                "source_event": r["source_event"], "fired": bool(r["fired"]), "created_at": r["created_at"],
            }
            for r in rows
        ]

    def purge_old_reminders(self, days: int = 7, max_records: int = 100):
        """Auto-purge fired reminders older than specified days and enforce max records cap."""
        cutoff_ts = time.time() - (days * 86400)
        with self._get_connection() as conn:
            try:
                conn.execute(
                    "DELETE FROM reminders WHERE fired = 1 AND (datetime(created_at) < datetime('now', ?) OR target_timestamp < ?)",
                    (f"-{days} days", cutoff_ts),
                )
                conn.execute("DELETE FROM reminders WHERE id NOT IN (SELECT id FROM reminders ORDER BY target_timestamp DESC LIMIT ?)", (max_records,))
                conn.commit()
            except Exception as e:
                logger.error(f"[!] Error purging old reminders: {e}")

    def save_habit_rule(self, key: str, action: str, target: str, preference: str):
        """Save or update persistent user habit rule (e.g. rejected suggestions, explicit protections)."""
        clean_key = (key or "").strip().lower()
        self._execute(
            """INSERT INTO habit_rules (key, action, target, preference, updated_at)
               VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
               ON CONFLICT(key) DO UPDATE SET
                   action = excluded.action, target = excluded.target,
                   preference = excluded.preference,
                   rejection_count = habit_rules.rejection_count + 1,
                   updated_at = CURRENT_TIMESTAMP""",
            (clean_key, action, target.lower().strip(), preference),
            f"save habit rule {clean_key}",
        )

    def get_habit_rules(self) -> Dict[str, Dict[str, Any]]:
        """Fetch all persistent user habit rules."""
        rows = self._fetch_all("SELECT * FROM habit_rules", err_label="load habit rules")
        return {
            r["key"]: {
                "action": r["action"],
                "target": r["target"],
                "preference": r["preference"],
                "rejection_count": r["rejection_count"],
                "updated_at": r["updated_at"],
            }
            for r in rows
        }

    def remove_habit_rule(self, key: str):
        """Remove a persistent habit rule."""
        self._execute("DELETE FROM habit_rules WHERE key = ?", (key.strip().lower(),), f"remove habit rule {key}")
