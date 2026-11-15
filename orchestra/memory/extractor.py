"""
OrchestraAI — Dynamic Insight Extractor
========================================
Extracts user preferences, traits, and facts from conversation history
using the LLM router and saves them to SQLite in idle batches.
"""

import logging
import threading
from typing import Optional

from .database import MemoryDatabase
from ..router import ModelRouter, ClassificationResult
from ..config import TaskType
from ..utils.json_utils import extract_json

logger = logging.getLogger("orchestra.memory.extractor")


class InsightExtractor:
    """Extracts long-term personalization facts from chat logs in the background."""

    EXTRACTION_INTERVAL = 300  # 5 minutes

    def __init__(self, db: MemoryDatabase, router: ModelRouter):
        self.db = db
        self.router = router
        self._timer: Optional[threading.Timer] = None
        self._running = False

    def start_background_timer(self):
        """Start the recurring background extraction timer."""
        if self._running:
            return
        self._running = True
        logger.info(f"[*] Background insight extractor started (interval: {self.EXTRACTION_INTERVAL}s).")
        self._schedule_next()

    def stop(self):
        """Stop the background extraction timer."""
        self._running = False
        if self._timer:
            self._timer.cancel()
            self._timer = None
        logger.info("[*] Background insight extractor stopped.")

    def _schedule_next(self):
        if not self._running:
            return
        self._timer = threading.Timer(self.EXTRACTION_INTERVAL, self._tick)
        self._timer.daemon = True
        self._timer.start()

    def _tick(self):
        try:
            self._run_batch_extraction()
        except Exception as e:
            logger.error(f"[!] Batch extraction tick failed: {e}")
        finally:
            self._schedule_next()

    def _run_batch_extraction(self):
        """Process unprocessed chat messages in a single batch LLM call."""
        unprocessed = self.db.get_unprocessed_messages(limit=40)
        if not unprocessed:
            return
        all_ids = [msg["id"] for msg in unprocessed]
        lines = [f"{'User' if m['role'] == 'user' else 'Assistant'}: {m['content'][:500]}" for m in unprocessed if m.get("content")]
        if not lines:
            self.db.mark_messages_processed(all_ids)
            return

        prompt = (
            "You are a silent memory extraction agent for a personalized AI assistant.\n"
            "Extract durable user facts, explicit preferences, or ongoing project context stated by the user. "
            "Ignore temporary requests, assistant suggestions, greetings, and clock/time-of-day observations (e.g., late-night or morning activity).\n\n"
            f"Recent conversation:\n{chr(10).join(lines)}\n\n"
            'Output ONLY valid JSON: {"insights": [{"category": "...", "key": "snake_case_key", "value": "...", "importance": 8}]}\n'
            'If none found, output {"insights": []}. No markdown or backticks.'
        )
        cls_res = ClassificationResult(task_type=TaskType.FAST_UTILITY, confidence=1.0, reasoning="Silent background batch memory insight extraction", raw_input=prompt)
        try:
            result, _ = self.router.route_text(prompt=prompt, classification=cls_res, system_prompt="You output ONLY valid raw JSON matching the schema. No markdown.")
            insights = extract_json(result.content).get("insights", [])
            logger.info(f"[*] Batch extraction found {len(insights)} insights from {len(unprocessed)} messages.")
            for item in insights:
                cat, key, val = item.get("category"), item.get("key"), item.get("value")
                if cat and key and val:
                    self.db.add_or_update_insight(category=cat, key=key, value=val, importance=item.get("importance", 5))
            self.db.mark_messages_processed(all_ids)
        except Exception as e:
            logger.error(f"[!] Error in batch memory extraction: {e}")
