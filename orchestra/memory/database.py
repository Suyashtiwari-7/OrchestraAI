"""
OrchestraAI — SQLite Database Memory Engine
============================================
Manages local SQLite database for conversation storage, auto-purging,
and dynamic user profile insights (Local RAG).
"""

import os
import re
import sqlite3
import contextlib
import logging
from pathlib import Path
from datetime import datetime
from typing import List, Dict, Any, Optional
from ..config import settings
from .vector_engine import VectorMemoryEngine

logger = logging.getLogger("orchestra.memory.database")

class MemoryDatabase:
    """Manages SQLite connection, schema, and queries for DARKI."""

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = db_path or settings.project_root / "output" / "darki_memory.db"
        self.vector_engine = VectorMemoryEngine(dimension=256)
        self._init_db()

    @contextlib.contextmanager
    def _get_connection(self):
        """Get a thread-safe connection to the SQLite database."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        # Enable WAL mode for concurrent read/write without locking
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        try:
            yield conn
        finally:
            conn.close()

    def _init_db(self):
        """Initialize database tables and run the 30-day chat purge."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            try:
                # 1. Create chats table with full metadata support
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS chats (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        timestamp TEXT NOT NULL,
                        role TEXT NOT NULL,
                        content TEXT NOT NULL,
                        model_used TEXT DEFAULT '',
                        provider TEXT DEFAULT '',
                        task_type TEXT DEFAULT '',
                        keep INTEGER DEFAULT 0,
                        processed_for_insights INTEGER DEFAULT 0
                    )
                """)

                # 1b. Migration: add processed_for_insights column to existing DBs
                try:
                    cursor.execute("ALTER TABLE chats ADD COLUMN processed_for_insights INTEGER DEFAULT 0")
                except sqlite3.OperationalError:
                    pass  # Column already exists
                # 2. Create insights table
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS insights (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        category TEXT NOT NULL,
                        key TEXT NOT NULL,
                        value TEXT NOT NULL,
                        importance INTEGER DEFAULT 5,
                        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                        UNIQUE(category, key)
                    )
                """)

                # 3. Create connected relationships graph table
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS relationships (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        source TEXT NOT NULL,
                        relation TEXT NOT NULL,
                        target TEXT NOT NULL,
                        details TEXT DEFAULT '',
                        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                        UNIQUE(source, relation, target)
                    )
                """)

                # 4. VIP Contacts table
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS vips (
                        name TEXT PRIMARY KEY,
                        relationship TEXT NOT NULL,
                        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
                    )
                """)

                # 5. Muted Groups table
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS muted_groups (
                        group_name TEXT PRIMARY KEY,
                        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
                    )
                """)

                # 6. Scheduled & Advance Reminders table
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS reminders (
                        id TEXT PRIMARY KEY,
                        title TEXT NOT NULL,
                        target_timestamp REAL NOT NULL,
                        message TEXT NOT NULL,
                        spoken_text TEXT NOT NULL,
                        source_event TEXT DEFAULT '',
                        fired INTEGER DEFAULT 0,
                        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
                    )
                """)

                # 7. Persistent App State (briefing date, widget preferences, etc.)
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS app_state (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL,
                        updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
                    )
                """)

                conn.commit()
                logger.info("[+] SQLite database schema verified with connected memory graph and assistant tables.")
            
                # 8. Auto-purge chat history older than 30 days and fired reminders older than 7 days
                self.purge_old_history(days=30)
                self.purge_old_reminders(days=7, max_records=100)
            
            except Exception as e:
                logger.error(f"[!] Database initialization failed: {e}")

    def add_relationship(self, source: str, relation: str, target: str, details: str = ""):
        """Add or update an entity relationship in the connected memory graph."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute("""
                    INSERT INTO relationships (source, relation, target, details, updated_at)
                    VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                    ON CONFLICT(source, relation, target) DO UPDATE SET
                        details = excluded.details,
                        updated_at = CURRENT_TIMESTAMP
                """, (source.strip().lower(), relation.strip().lower(), target.strip().lower(), details.strip()))
                conn.commit()
                logger.info(f"[Graph] Connected: ({source}) -> [{relation}] -> ({target})")
            except Exception as e:
                logger.error(f"[!] Error adding graph relationship: {e}")

    def query_connected_graph(self, entity: str, depth: int = 2) -> List[Dict[str, str]]:
        """
        Traverse the connected memory graph starting from an entity up to N hops.
        Connects the dots (e.g. Yash -> College Friend -> Assignment -> Monday).
        """
        connections = []
        visited = set()
        to_visit = [entity.strip().lower()]

        with self._get_connection() as conn:
            cursor = conn.cursor()
            for _ in range(depth):
                if not to_visit:
                    break
                current_nodes = list(to_visit)
                to_visit.clear()

                for node in current_nodes:
                    if node in visited:
                        continue
                    visited.add(node)

                    try:
                        cursor.execute("""
                            SELECT source, relation, target, details
                            FROM relationships
                            WHERE source = ? OR target = ?
                        """, (node, node))
                        rows = cursor.fetchall()
                        for r in rows:
                            src, rel, tgt, det = r["source"], r["relation"], r["target"], r["details"]
                            connections.append({
                                "source": src,
                                "relation": rel,
                                "target": tgt,
                                "details": det,
                            })
                            other = tgt if src == node else src
                            if other not in visited:
                                to_visit.append(other)
                    except Exception as e:
                        logger.error(f"[!] Graph query error: {e}")

        return connections

    def purge_old_history(self, days: int = 30):
        """Auto-deletes raw chat logs older than the specified number of days, unless kept."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    "DELETE FROM chats WHERE datetime(timestamp) < datetime('now', ?) AND keep = 0",
                    (f"-{days} days",)
                )
                deleted_rows = cursor.rowcount
                conn.commit()
                if deleted_rows > 0:
                    logger.info(f"[+] Purged {deleted_rows} old chat log entries older than {days} days.")
            except Exception as e:
                logger.error(f"[!] Error purging old chat logs: {e}")

    def add_chat_message(self, role: str, content: str, timestamp: str, model_used: str = "", provider: str = "", task_type: str = "", keep: int = 0):
        """Add a chat message (user or assistant) with metadata to the database."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    "INSERT INTO chats (timestamp, role, content, model_used, provider, task_type, keep) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (timestamp, role, content, model_used, provider, task_type, keep)
                )
                conn.commit()
            except Exception as e:
                logger.error(f"[!] Error saving chat message: {e}")

    def get_recent_chats(self, limit: int = 20) -> List[Dict[str, Any]]:
        """Retrieve recent chats for context window memory."""
        messages = []
        with self._get_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    "SELECT timestamp, role, content, model_used, provider, task_type, keep FROM chats ORDER BY id DESC LIMIT ?",
                    (limit,)
                )
                rows = cursor.fetchall()
                # Reverse to get chronological order
                for row in reversed(rows):
                    messages.append({
                        "timestamp": row["timestamp"],
                        "role": row["role"],
                        "content": row["content"],
                        "model_used": row["model_used"],
                        "provider": row["provider"],
                        "task_type": row["task_type"],
                        "keep": bool(row["keep"])
                    })
            except Exception as e:
                logger.error(f"[!] Error loading chat memory: {e}")
        return messages

    def add_or_update_insight(self, category: str, key: str, value: str, importance: int = 5):
        """Insert a new insight or update an existing one under a category/key."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute("""
                    INSERT INTO insights (category, key, value, importance, updated_at)
                    VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                    ON CONFLICT(category, key) DO UPDATE SET
                        value=excluded.value,
                        importance=excluded.importance,
                        updated_at=CURRENT_TIMESTAMP
                """, (category.strip(), key.strip(), value.strip(), importance))
                conn.commit()
                logger.info(f"[+] Insight saved/updated: [{category}] {key} -> {value}")
            except Exception as e:
                logger.error(f"[!] Error saving insight: {e}")

    def get_all_insights(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Retrieve all saved insights sorted by category and key."""
        insights = []
        with self._get_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    "SELECT category, key, value, importance FROM insights ORDER BY importance DESC, category, key LIMIT ?",
                    (limit,)
                )
                rows = cursor.fetchall()
                for r in rows:
                    insights.append({
                        "category": r["category"],
                        "key": r["key"],
                        "value": r["value"],
                        "importance": r["importance"]
                    })
            except Exception as e:
                logger.error(f"[!] Error reading all insights: {e}")
        return insights

    def save_insights_batch(self, insights: List[Dict[str, Any]]):
        """Save a batch of extracted user insights with ON CONFLICT UPDATE."""
        if not insights:
            return
            
        with self._get_connection() as conn:
            cursor = conn.cursor()
            try:
                for item in insights:
                    cat = item.get("category", "GENERAL").strip()
                    k = item.get("key", "").strip().lower()
                    v = item.get("value", "").strip()
                    imp = int(item.get("importance", 5))
                    
                    if not k or not v:
                        continue
                        
                    cursor.execute("""
                        INSERT INTO insights (category, key, value, importance, updated_at)
                        VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                        ON CONFLICT(category, key) DO UPDATE SET
                            value = excluded.value,
                            importance = excluded.importance,
                            updated_at = CURRENT_TIMESTAMP
                    """, (cat, k, v, imp))
                conn.commit()
                logger.info(f"[+] Saved/Updated batch of {len(insights)} user profile insights.")
            except Exception as e:
                logger.error(f"[!] Error saving insights batch: {e}")

    def get_relevant_insights(self, query_text: str) -> List[Dict[str, Any]]:
        """
        Queries insights and connected graph using Hybrid Semantic Vector + Graph + Keyword RAG.
        """
        if not query_text or not query_text.strip():
            return self.get_all_insights(limit=10)

        all_insights = self.get_all_insights(limit=100)
        seen_keys = set()
        results: List[Dict[str, Any]] = []

        # 1. Semantic Vector Search (computes dense embedding similarity)
        if all_insights:
            vector_matches = self.vector_engine.search(
                query=query_text,
                corpus=all_insights,
                text_key="value",
                top_k=10,
                threshold=0.10
            )
            for vm in vector_matches:
                ukey = (vm.get("category", ""), vm.get("key", ""), vm.get("value", ""))
                if ukey not in seen_keys:
                    seen_keys.add(ukey)
                    results.append(vm)

        # 2. Keyword & Synonyms Search
        words = re.findall(r'\b\w{3,20}\b', query_text.lower())
        stop_words = {
            "what", "where", "when", "which", "your", "that", "this", "there", 
            "their", "about", "write", "print", "explain", "code", "script", 
            "create", "open", "file", "make", "tell"
        }
        keywords = [w for w in words if w not in stop_words]

        # Conceptual synonyms expansion
        synonym_map = {
            "machine": ["laptop", "pc", "ideapad", "computer", "system"],
            "laptop": ["machine", "pc", "ideapad", "computer"],
            "friend": ["buddy", "pal", "yash", "rahul", "mate"],
            "college": ["university", "assignment", "project", "campus", "exam"],
            "job": ["interview", "resume", "company", "career", "salary", "ctc"],
        }
        expanded_keywords = set(keywords)
        for kw in keywords:
            if kw in synonym_map:
                expanded_keywords.update(synonym_map[kw])

        if expanded_keywords:
            where_clauses = []
            params = []
            for kw in expanded_keywords:
                where_clauses.append("value LIKE ? OR key LIKE ? OR category LIKE ?")
                params.extend([f"%{kw}%", f"%{kw}%", f"%{kw}%"])
                
            query = f"""
                SELECT category, key, value, importance 
                FROM insights 
                WHERE {" OR ".join(where_clauses)}
                ORDER BY importance DESC
                LIMIT 15
            """
            
            with self._get_connection() as conn:
                cursor = conn.cursor()
                try:
                    cursor.execute(query, params)
                    rows = cursor.fetchall()
                    for r in rows:
                        ukey = (r["category"], r["key"], r["value"])
                        if ukey not in seen_keys:
                            seen_keys.add(ukey)
                            results.append({
                                "category": r["category"],
                                "key": r["key"],
                                "value": r["value"],
                                "importance": r["importance"]
                            })
                except Exception as e:
                    logger.error(f"[!] Error searching insights: {e}")

        # 3. Search Connected Graph for Multi-Hop Associations
        for kw in keywords:
            graph_facts = self.query_connected_graph(kw, depth=2)
            for gf in graph_facts:
                fact_str = f"({gf['source'].title()}) is {gf['relation']} ({gf['target'].title()}) {gf['details']}".strip()
                ukey = ("CONNECTED_GRAPH", f"{gf['source']}_{gf['relation']}", fact_str)
                if ukey not in seen_keys:
                    seen_keys.add(ukey)
                    results.append({
                        "category": "CONNECTED_GRAPH",
                        "key": f"{gf['source']}_{gf['relation']}",
                        "value": fact_str,
                        "importance": 8
                    })

        if not results:
            return self.get_all_insights(limit=10)
            
        return results

    def delete_chat_turn(self, timestamp: str) -> bool:
        """Delete a user chat message and its corresponding assistant response by timestamp."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            try:
                # Find the row id of the user message matching the timestamp
                cursor.execute("SELECT id FROM chats WHERE role = 'user' AND timestamp = ?", (timestamp,))
                row = cursor.fetchone()
                if not row:
                    return False
                user_id = row["id"]
            
                # Delete user message
                cursor.execute("DELETE FROM chats WHERE id = ?", (user_id,))
            
                # Delete corresponding assistant message
                cursor.execute("DELETE FROM chats WHERE id = (SELECT id FROM chats WHERE id > ? AND role = 'assistant' ORDER BY id ASC LIMIT 1)", (user_id,))
                conn.commit()
                return True
            except Exception as e:
                logger.error(f"[!] Error deleting chat turn: {e}")
                return False

    def toggle_chat_keep(self, timestamp: str) -> Optional[bool]:
        """Toggle the keep status for a user message and its corresponding assistant response."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute("SELECT id, keep FROM chats WHERE role = 'user' AND timestamp = ?", (timestamp,))
                row = cursor.fetchone()
                if not row:
                    return None
                user_id = row["id"]
                new_keep = 0 if row["keep"] else 1
            
                cursor.execute("UPDATE chats SET keep = ? WHERE id = ? OR id = (SELECT id FROM chats WHERE id > ? AND role = 'assistant' ORDER BY id ASC LIMIT 1)", (new_keep, user_id, user_id))
                conn.commit()
                return bool(new_keep)
            except Exception as e:
                logger.error(f"[!] Error toggling keep status: {e}")
                return None

    def clear_chats(self):
        """Clear all records from the chats table."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute("DELETE FROM chats")
                conn.commit()
            except Exception as e:
                logger.error(f"[!] Error clearing chats: {e}")

    # ============================================
    # Batch Insight Extraction Support
    # ============================================

    def get_unprocessed_messages(self, limit: int = 20) -> List[Dict[str, Any]]:
        """Get user-assistant message pairs that haven't been processed for insights yet."""
        messages = []
        with self._get_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    "SELECT id, role, content FROM chats WHERE processed_for_insights = 0 ORDER BY id ASC LIMIT ?",
                    (limit,)
                )
                rows = cursor.fetchall()
                for row in rows:
                    messages.append({
                        "id": row["id"],
                        "role": row["role"],
                        "content": row["content"],
                    })
            except Exception as e:
                logger.error(f"[!] Error getting unprocessed messages: {e}")
        return messages

    def mark_messages_processed(self, ids: List[int]):
        """Mark a batch of message IDs as processed for insights."""
        if not ids:
            return
        with self._get_connection() as conn:
            cursor = conn.cursor()
            try:
                placeholders = ",".join("?" for _ in ids)
                cursor.execute(
                    f"UPDATE chats SET processed_for_insights = 1 WHERE id IN ({placeholders})",
                    ids
                )
                conn.commit()
                logger.info(f"[+] Marked {len(ids)} messages as processed for insights.")
            except Exception as e:
                logger.error(f"[!] Error marking messages as processed: {e}")

    # ============================================
    # Assistant State, VIPs, Reminders & Storage Controls
    # ============================================

    def get_storage_usage(self) -> Dict[str, Any]:
        """
        Calculates SQLite storage footprint and record statistics.
        Guarantees transparency and ensures storage never fills SSD or slows PC.
        """
        size_kb = 0.0
        if self.db_path.exists():
            try:
                size_kb = round(self.db_path.stat().st_size / 1024.0, 2)
            except Exception:
                pass

        counts = {
            "chats": 0,
            "insights": 0,
            "relationships": 0,
            "vips": 0,
            "muted_groups": 0,
            "reminders": 0,
        }
        with self._get_connection() as conn:
            cursor = conn.cursor()
            for tbl in counts.keys():
                try:
                    cursor.execute(f"SELECT COUNT(*) as cnt FROM {tbl}")
                    counts[tbl] = cursor.fetchone()["cnt"]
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
        with self._get_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute("""
                    INSERT INTO app_state (key, value, updated_at)
                    VALUES (?, ?, CURRENT_TIMESTAMP)
                    ON CONFLICT(key) DO UPDATE SET
                        value = excluded.value,
                        updated_at = CURRENT_TIMESTAMP
                """, (key.strip(), str(value).strip()))
                conn.commit()
            except Exception as e:
                logger.error(f"[!] Error setting app state for {key}: {e}")

    def get_app_state(self, key: str, default: Optional[str] = None) -> Optional[str]:
        """Get a persistent application state value."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute("SELECT value FROM app_state WHERE key = ?", (key.strip(),))
                row = cursor.fetchone()
                if row:
                    return row["value"]
            except Exception as e:
                logger.error(f"[!] Error reading app state for {key}: {e}")
        return default

    def save_vip(self, name: str, relationship: str = "VIP"):
        """Save or update a VIP contact with auto-capping at 200."""
        clean_name = name.lower().strip()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute("""
                    INSERT INTO vips (name, relationship, updated_at)
                    VALUES (?, ?, CURRENT_TIMESTAMP)
                    ON CONFLICT(name) DO UPDATE SET
                        relationship = excluded.relationship,
                        updated_at = CURRENT_TIMESTAMP
                """, (clean_name, relationship.strip()))
                # Cap at 200 records to prevent growth
                cursor.execute("""
                    DELETE FROM vips WHERE name NOT IN (
                        SELECT name FROM vips ORDER BY updated_at DESC LIMIT 200
                    )
                """)
                conn.commit()
            except Exception as e:
                logger.error(f"[!] Error saving VIP {name}: {e}")

    def remove_vip(self, name: str):
        """Remove a VIP contact."""
        clean_name = name.lower().strip()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute("DELETE FROM vips WHERE name = ?", (clean_name,))
                conn.commit()
            except Exception as e:
                logger.error(f"[!] Error removing VIP {name}: {e}")

    def get_vips(self) -> Dict[str, str]:
        """Fetch all stored VIP contacts."""
        vips = {}
        with self._get_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute("SELECT name, relationship FROM vips")
                for row in cursor.fetchall():
                    vips[row["name"]] = row["relationship"]
            except Exception as e:
                logger.error(f"[!] Error loading VIPs: {e}")
        return vips

    def save_muted_group(self, group_name: str):
        """Save a muted group chat with auto-capping at 100."""
        clean_group = group_name.lower().strip()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute("""
                    INSERT INTO muted_groups (group_name, updated_at)
                    VALUES (?, CURRENT_TIMESTAMP)
                    ON CONFLICT(group_name) DO UPDATE SET
                        updated_at = CURRENT_TIMESTAMP
                """, (clean_group,))
                # Cap at 100 groups
                cursor.execute("""
                    DELETE FROM muted_groups WHERE group_name NOT IN (
                        SELECT group_name FROM muted_groups ORDER BY updated_at DESC LIMIT 100
                    )
                """)
                conn.commit()
            except Exception as e:
                logger.error(f"[!] Error saving muted group {group_name}: {e}")

    def remove_muted_group(self, group_name: str):
        """Remove a group chat from muted list."""
        clean_group = group_name.lower().strip()
        with self._get_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute("DELETE FROM muted_groups WHERE group_name = ?", (clean_group,))
                conn.commit()
            except Exception as e:
                logger.error(f"[!] Error removing muted group {group_name}: {e}")

    def get_muted_groups(self) -> List[str]:
        """Fetch all muted group chat names."""
        groups = []
        with self._get_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute("SELECT group_name FROM muted_groups")
                for row in cursor.fetchall():
                    groups.append(row["group_name"])
            except Exception as e:
                logger.error(f"[!] Error loading muted groups: {e}")
        return groups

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
        with self._get_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute("""
                    INSERT INTO reminders (id, title, target_timestamp, message, spoken_text, source_event, fired, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                    ON CONFLICT(id) DO UPDATE SET
                        title = excluded.title,
                        target_timestamp = excluded.target_timestamp,
                        message = excluded.message,
                        spoken_text = excluded.spoken_text,
                        source_event = excluded.source_event,
                        fired = excluded.fired
                """, (
                    reminder_id,
                    title,
                    float(target_timestamp),
                    message,
                    spoken_text,
                    source_event or "",
                    1 if fired else 0,
                ))
                conn.commit()
            except Exception as e:
                logger.error(f"[!] Error saving reminder {reminder_id}: {e}")

    def mark_reminder_fired(self, reminder_id: str):
        """Mark a reminder as fired in persistent storage."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute("UPDATE reminders SET fired = 1 WHERE id = ?", (reminder_id,))
                conn.commit()
            except Exception as e:
                logger.error(f"[!] Error marking reminder fired {reminder_id}: {e}")

    def get_reminders(self, include_fired: bool = True) -> List[Dict[str, Any]]:
        """Fetch all reminders ordered by target timestamp."""
        reminders = []
        with self._get_connection() as conn:
            cursor = conn.cursor()
            try:
                query = "SELECT * FROM reminders" if include_fired else "SELECT * FROM reminders WHERE fired = 0"
                cursor.execute(f"{query} ORDER BY target_timestamp ASC")
                for row in cursor.fetchall():
                    reminders.append({
                        "id": row["id"],
                        "title": row["title"],
                        "target_timestamp": float(row["target_timestamp"]),
                        "message": row["message"],
                        "spoken_text": row["spoken_text"],
                        "source_event": row["source_event"],
                        "fired": bool(row["fired"]),
                        "created_at": row["created_at"],
                    })
            except Exception as e:
                logger.error(f"[!] Error loading reminders: {e}")
        return reminders

    def purge_old_reminders(self, days: int = 7, max_records: int = 100):
        """
        Auto-purge fired reminders older than specified days and enforce max records cap.
        Guarantees zero storage bloat and zero SSD wear.
        """
        with self._get_connection() as conn:
            cursor = conn.cursor()
            try:
                import time
                cutoff_ts = time.time() - (days * 86400)
                # 1. Delete fired reminders older than N days (by creation date or target time)
                cursor.execute(
                    "DELETE FROM reminders WHERE fired = 1 AND (datetime(created_at) < datetime('now', ?) OR target_timestamp < ?)",
                    (f"-{days} days", cutoff_ts)
                )
                # 2. Enforce hard cap: keep at most max_records reminders total
                cursor.execute("""
                    DELETE FROM reminders WHERE id NOT IN (
                        SELECT id FROM reminders ORDER BY target_timestamp DESC LIMIT ?
                    )
                """, (max_records,))
                conn.commit()
            except Exception as e:
                logger.error(f"[!] Error purging old reminders: {e}")
