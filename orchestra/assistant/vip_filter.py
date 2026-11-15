"""
OrchestraAI — VIP & Smart Urgency Filter
=========================================
3-Tier Contact Categorization & AI-Powered Urgency Scoring:
- Tier 1 (VIP): Always alert immediately.
- Tier 2 (Standard): Alert only on actionable questions, meetings, or deadlines.
- Tier 3 (Muted Groups): Silent unless directly @mentioned.
"""

import logging
from enum import Enum
from dataclasses import dataclass
from typing import Dict, Any, Optional, Set, Callable

from ..router import ModelRouter, ClassificationResult
from ..config import TaskType
from ..utils.json_utils import extract_json

logger = logging.getLogger("orchestra.assistant.vip")


class ContactTier(Enum):
    TIER_1_VIP = "VIP"
    TIER_2_STANDARD = "STANDARD"
    TIER_3_MUTED = "MUTED"


@dataclass
class PriorityEvaluation:
    """Evaluation result for an incoming notification/message."""
    should_alert: bool
    tier: ContactTier
    urgency_score: int
    reason: str
    action_required: bool = False
    event_detected: Optional[str] = None
    event_date: Optional[str] = None
    event_time: Optional[str] = None


class VIPFilter:
    """Manages VIP lists, muted groups, and AI message urgency classification with SQLite persistence."""

    def __init__(self, router: Optional[ModelRouter] = None, db: Optional[Any] = None):
        self.router = router
        self.db = db
        if self.db is None:
            try:
                from ..memory.database import MemoryDatabase
                self.db = MemoryDatabase()
            except Exception:
                self.db = None

        self._vips: Dict[str, str] = {}
        self._muted_groups: Set[str] = set()
        if self.db:
            try:
                self._vips = self.db.get_vips()
                self._muted_groups = set(self.db.get_muted_groups())
                logger.info(f"[Assistant] Loaded {len(self._vips)} VIPs and {len(self._muted_groups)} muted groups from DB.")
            except Exception as e:
                logger.debug(f"[Assistant] Could not load persisted VIPs: {e}")

    @property
    def vip_contacts(self) -> Dict[str, str]:
        """Public accessor for persisted Tier 1 VIP contacts."""
        return dict(self._vips)

    def _db_sync(self, label: str, fn: Callable[[Any], None]):
        if not self.db:
            return
        try:
            fn(self.db)
        except Exception as e:
            logger.debug(f"[Assistant] DB {label} failed: {e}")

    def add_vip(self, name: str, relationship: str = "VIP"):
        """Add a contact to Tier 1 VIP whitelist and persist."""
        clean = name.lower().strip()
        self._vips[clean] = relationship
        self._db_sync("save VIP", lambda db: db.save_vip(clean, relationship))
        logger.info(f"[Assistant] Added VIP contact: {name} ({relationship})")

    def remove_vip(self, name: str):
        """Remove a contact from VIP whitelist and persist."""
        clean = name.lower().strip()
        self._vips.pop(clean, None)
        self._db_sync("remove VIP", lambda db: db.remove_vip(clean))

    def mute_group(self, group_name: str):
        """Add a group chat to Tier 3 Muted list and persist."""
        clean = group_name.lower().strip()
        self._muted_groups.add(clean)
        self._db_sync("save muted group", lambda db: db.save_muted_group(clean))
        logger.info(f"[Assistant] Muted group chat: {group_name}")

    def unmute_group(self, group_name: str):
        """Unmute a group chat and persist."""
        clean = group_name.lower().strip()
        self._muted_groups.discard(clean)
        self._db_sync("remove muted group", lambda db: db.remove_muted_group(clean))

    def get_tier(self, sender: str, is_group: bool = False) -> ContactTier:
        """Determine contact tier for a sender or group."""
        clean = sender.lower().strip()
        if clean in self._vips:
            return ContactTier.TIER_1_VIP
        if is_group and clean in self._muted_groups:
            return ContactTier.TIER_3_MUTED
        return ContactTier.TIER_2_STANDARD

    def evaluate_message(
        self,
        sender: str,
        message: str,
        is_group: bool = False,
        has_direct_mention: bool = False,
    ) -> PriorityEvaluation:
        """Evaluate incoming message importance using tier rules + AI urgency analysis."""
        tier = self.get_tier(sender, is_group=is_group)

        if tier == ContactTier.TIER_1_VIP:
            relation = self._vips.get(sender.lower().strip(), "VIP")
            return PriorityEvaluation(
                should_alert=True,
                tier=ContactTier.TIER_1_VIP,
                urgency_score=9,
                reason=f"Message from Tier 1 VIP contact ({sender} - {relation}).",
                action_required=True,
            )

        if tier == ContactTier.TIER_3_MUTED and not has_direct_mention:
            return PriorityEvaluation(
                should_alert=False,
                tier=ContactTier.TIER_3_MUTED,
                urgency_score=1,
                reason=f"Muted group chat ({sender}). No direct mention.",
                action_required=False,
            )

        return self._ai_evaluate_urgency(sender, message, has_direct_mention)

    def _ai_evaluate_urgency(self, sender: str, message: str, has_direct_mention: bool) -> PriorityEvaluation:
        """Classify urgency, meeting requests, and deadlines via LLM or heuristic fallback."""
        if not self.router:
            urgent_kws = ("urgent", "call me", "meet", "interview", "deadline", "important", "asap", "by 5", "by 4")
            is_urgent = has_direct_mention or any(kw in message.lower() for kw in urgent_kws)
            return PriorityEvaluation(
                should_alert=is_urgent, tier=ContactTier.TIER_2_STANDARD, urgency_score=8 if is_urgent else 3,
                reason="Heuristic evaluation: Actionable keyword detected" if is_urgent else "Casual message",
                action_required=is_urgent,
            )

        prompt = (
            f'Analyze this incoming message from "{sender}":\n"{message}"\n'
            f"Directly Mentioned User: {has_direct_mention}\n\n"
            'Output raw JSON: {"should_alert": bool, "urgency_score": 1-10, "reason": "short", '
            '"action_required": bool, "event_detected": "Meeting/Interview/Task/None", '
            '"event_date": "YYYY-MM-DD or null", "event_time": "HH:MM or null"}. '
            "Ignore casual banter/memes; alert on meetings, interviews, deadlines, or direct action requests."
        )
        cls_res = ClassificationResult(task_type=TaskType.FAST_UTILITY, confidence=1.0, reasoning="Fast notification importance classification", raw_input=prompt)
        try:
            result, _ = self.router.route_text(prompt=prompt, classification=cls_res, system_prompt="You are a strict JSON classifier. Output ONLY valid raw JSON.")
            data = extract_json(result.content)
            return PriorityEvaluation(
                should_alert=bool(data.get("should_alert", False)), tier=ContactTier.TIER_2_STANDARD,
                urgency_score=int(data.get("urgency_score", 5)), reason=data.get("reason", "AI classified"),
                action_required=bool(data.get("action_required", False)), event_detected=data.get("event_detected"),
                event_date=data.get("event_date"), event_time=data.get("event_time"),
            )
        except Exception as e:
            logger.debug(f"[Assistant] AI urgency evaluation error: {e}")
            return PriorityEvaluation(should_alert=has_direct_mention, tier=ContactTier.TIER_2_STANDARD, urgency_score=5, reason="Default fallback evaluation")
