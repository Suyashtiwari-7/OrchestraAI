"""
OrchestraAI — Proactive Executive Assistant Engine
===================================================
Coordinates NotificationListener, VIPFilter, ScheduledReminders, and spoken alerts.
"""

import time
import logging
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Dict, Any, List, Optional, Callable

from .vip_filter import VIPFilter, ContactTier, PriorityEvaluation
from .notification_listener import NotificationListener, CapturedNotification
from ..router import ModelRouter

logger = logging.getLogger("orchestra.assistant.engine")


@dataclass
class ScheduledReminder:
    """Represents a scheduled advance or real-time reminder."""
    id: str
    title: str
    target_timestamp: float
    message: str
    spoken_text: str
    source_event: Optional[str] = None
    fired: bool = False


class ProactiveEngine:
    """Central engine for proactive notifications, VIP filtering, and advance event reminders."""

    _instance: Optional["ProactiveEngine"] = None
    REMINDER_CHECK_INTERVAL = 5.0
    MAX_RECENT_ALERTS = 50

    @classmethod
    def get_instance(cls) -> Optional["ProactiveEngine"]:
        """Return the active singleton instance if initialized."""
        return cls._instance

    def __init__(
        self,
        router: Optional[ModelRouter] = None,
        on_voice_alert: Optional[Callable[[str], None]] = None,
        on_notification_alert: Optional[Callable[[Dict[str, Any]], None]] = None,
        db: Optional[Any] = None,
    ):
        ProactiveEngine._instance = self
        self.router = router
        self.db = db
        import os
        if self.db is None and not os.environ.get("PYTEST_CURRENT_TEST"):
            try:
                from ..memory.database import MemoryDatabase
                self.db = MemoryDatabase()
            except Exception:
                self.db = None

        self.vip_filter = VIPFilter(router=router, db=self.db)
        self.listener = NotificationListener(on_notification=self._handle_incoming_notification)

        from .ambient_observer import AmbientObserver
        self.ambient_observer = AmbientObserver(
            router=router,
            on_nudge=self._handle_ambient_nudge,
            user_name="Suyash",
        )

        self.on_voice_alert = on_voice_alert
        self.on_notification_alert = on_notification_alert

        self._reminders: List[ScheduledReminder] = []
        self._recent_alerts: List[Dict[str, Any]] = []
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()

        if self.db:
            try:
                stored = self.db.get_reminders(include_fired=False)
                now = time.time()
                for s in stored:
                    target_ts = float(s["target_timestamp"])
                    # If reminder expired > 60s ago, mark fired silently to prevent stale boot floods
                    if target_ts < (now - 60.0):
                        try:
                            self.db.mark_reminder_fired(s["id"])
                        except Exception:
                            pass
                        continue

                    self._reminders.append(ScheduledReminder(
                        id=s["id"],
                        title=s["title"],
                        target_timestamp=target_ts,
                        message=s["message"],
                        spoken_text=s["spoken_text"],
                        source_event=s.get("source_event"),
                        fired=s.get("fired", False),
                    ))
                if self._reminders:
                    logger.info(f"[Assistant] Loaded {len(self._reminders)} pending reminders from SQLite memory.")
            except Exception as e:
                logger.debug(f"[Assistant] Error loading reminders from DB: {e}")

    def start(self):
        """Start the proactive assistant, reminder loop, and ambient sensory observer."""
        if self._running:
            return
        self._running = True
        self.listener.start()
        if hasattr(self, "ambient_observer") and self.ambient_observer:
            self.ambient_observer.start()
        self._thread = threading.Thread(target=self._reminder_loop, daemon=True, name="ProactiveEngineThread")
        self._thread.start()
        logger.info("[*] Proactive Executive Assistant Engine started with Ambient Sensory Perception.")

    def stop(self):
        """Stop the proactive assistant and ambient observer."""
        self._running = False
        self.listener.stop()
        if hasattr(self, "ambient_observer") and self.ambient_observer:
            self.ambient_observer.stop()
        if self._thread:
            self._thread.join(timeout=2.0)
            self._thread = None
        logger.info("[*] Proactive Executive Assistant Engine stopped.")

    def _handle_ambient_nudge(self, payload: Dict[str, Any]):
        """Emit ambient contextual assistance to voice and notification channels."""
        spoken = payload.get("spoken_text") or payload.get("body") or ""
        self._emit_alert(payload, spoken, voice_first=False)

    def _emit_alert(self, payload: Dict[str, Any], spoken_msg: str, voice_first: bool = False):
        with self._lock:
            self._recent_alerts.append({**payload, "timestamp": time.time()})
            if len(self._recent_alerts) > self.MAX_RECENT_ALERTS:
                del self._recent_alerts[:-self.MAX_RECENT_ALERTS]

        callbacks = (
            ((self.on_voice_alert, spoken_msg, "voice"), (self.on_notification_alert, payload, "notification"))
            if voice_first
            else ((self.on_notification_alert, payload, "notification"), (self.on_voice_alert, spoken_msg, "voice"))
        )
        for cb, arg, label in callbacks:
            if cb:
                try:
                    cb(arg)
                except Exception as e:
                    logger.error(f"[Assistant] {label.title()} callback error: {e}")

    def _handle_incoming_notification(self, notif: CapturedNotification):
        """Evaluate an incoming notification through VIP and AI urgency filters."""
        eval_res = self.vip_filter.evaluate_message(
            sender=notif.sender,
            message=notif.body,
            is_group=notif.is_group,
            has_direct_mention=notif.has_direct_mention,
        )
        if not eval_res.should_alert:
            logger.debug(f"[Assistant] Suppressed low-priority notification from {notif.sender}: {eval_res.reason}")
            return

        if notif.has_direct_mention:
            spoken_msg = "Excuse me Suyash, you were directly mentioned in a WhatsApp group chat."
        elif eval_res.tier == ContactTier.TIER_1_VIP:
            spoken_msg = f"Hey Suyash, VIP message from {notif.sender}: {notif.body[:80]}"
        else:
            spoken_msg = f"Heads up Suyash, important update from {notif.sender}: {notif.body[:80]}"

        logger.info(f"[Assistant] PROACTIVE ALERT: {spoken_msg}")
        self._emit_alert(
            {
                "sender": notif.sender,
                "title": notif.title,
                "body": notif.body,
                "urgency": eval_res.urgency_score,
                "tier": eval_res.tier.value,
                "spoken_text": spoken_msg,
            },
            spoken_msg,
        )

        if eval_res.event_detected and eval_res.event_date:
            self._schedule_advance_event_reminder(eval_res)

    def _schedule_advance_event_reminder(self, eval_res: PriorityEvaluation):
        """Schedule an automatic advance reminder (1 day prior at 9 AM) for a detected event."""
        try:
            event_dt = datetime.strptime(eval_res.event_date, "%Y-%m-%d")
            advance_dt = (event_dt - timedelta(days=1)).replace(hour=9, minute=0, second=0)
            advance_ts = advance_dt.timestamp()
            if advance_ts > time.time():
                self.schedule_reminder(ScheduledReminder(
                    id=f"event_{int(advance_ts)}",
                    title=f"Upcoming {eval_res.event_detected}",
                    target_timestamp=advance_ts,
                    message=f"Reminder: You have a {eval_res.event_detected} tomorrow ({eval_res.event_date})!",
                    spoken_text=f"Good morning Suyash! Quick reminder: You have a {eval_res.event_detected} tomorrow, {eval_res.event_date}.",
                    source_event=eval_res.event_detected,
                ))
                logger.info(f"[Assistant] Auto-scheduled advance reminder for {eval_res.event_detected} on {advance_dt:%Y-%m-%d %H:%M}")
        except Exception as e:
            logger.debug(f"[Assistant] Could not parse event date for advance reminder: {e}")

    def schedule_reminder(self, reminder: ScheduledReminder):
        """Add a reminder to the schedule and persist to SQLite."""
        with self._lock:
            self._reminders.append(reminder)
        if self.db:
            try:
                self.db.save_reminder(
                    reminder_id=reminder.id,
                    title=reminder.title,
                    target_timestamp=reminder.target_timestamp,
                    message=reminder.message,
                    spoken_text=reminder.spoken_text,
                    source_event=reminder.source_event,
                    fired=reminder.fired,
                )
            except Exception as e:
                logger.debug(f"[Assistant] Error persisting reminder: {e}")

    def register_reminder(self, title: str, target_timestamp: float, message: str, spoken_text: str = ""):
        """Register a new reminder by title and target timestamp."""
        import uuid
        self.schedule_reminder(ScheduledReminder(
            id=f"rem_{int(time.time())}_{uuid.uuid4().hex[:6]}",
            title=title,
            target_timestamp=target_timestamp,
            message=message,
            spoken_text=spoken_text or f"Time's up for: {title}",
        ))

    def _reminder_loop(self):
        """Check for due reminders and fire them with stale suppression and deduplication."""
        while self._running:
            now = time.time()
            due_reminders = []
            with self._lock:
                for rem in self._reminders:
                    if not rem.fired and now >= rem.target_timestamp:
                        rem.fired = True
                        # If a reminder expired more than 120s ago (e.g. computer asleep), don't blast user
                        if (now - rem.target_timestamp) <= 120.0:
                            due_reminders.append(rem)
                        elif self.db:
                            try:
                                self.db.mark_reminder_fired(rem.id)
                            except Exception:
                                pass

            # Deduplicate due reminders within this tick
            seen_signatures = set()
            for rem in due_reminders:
                norm_key = (rem.title.strip().lower(), rem.message.strip().lower())
                if norm_key in seen_signatures:
                    if self.db:
                        try:
                            self.db.mark_reminder_fired(rem.id)
                        except Exception:
                            pass
                    continue
                seen_signatures.add(norm_key)

                logger.info(f"[Assistant] FIRING SCHEDULED REMINDER: {rem.title}")
                if self.db:
                    try:
                        self.db.mark_reminder_fired(rem.id)
                    except Exception as e:
                        logger.debug(f"[Assistant] Error marking reminder fired in DB: {e}")
                self._emit_alert(
                    {
                        "sender": "DARKI Assistant",
                        "title": rem.title,
                        "body": rem.message,
                        "urgency": 9,
                        "tier": "VIP",
                        "spoken_text": rem.spoken_text,
                    },
                    rem.spoken_text,
                    voice_first=True,
                )

            time.sleep(self.REMINDER_CHECK_INTERVAL)

    def get_all_reminders(self) -> List[Dict[str, Any]]:
        """Return list of all scheduled reminders."""
        with self._lock:
            return [
                {
                    "id": rem.id,
                    "title": rem.title,
                    "target_time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(rem.target_timestamp)),
                    "message": rem.message,
                    "fired": rem.fired,
                }
                for rem in self._reminders
            ]
