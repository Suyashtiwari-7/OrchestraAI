"""
OrchestraAI — Thread-Safe Event Bus for Real-Time Desktop & Web Sync
====================================================================
Broadcasts real-time events (character switches, proactive alerts, due reminders,
voice status, and future screen annotations) over SSE (`GET /api/events`) to all
connected Desktop Widget and Web UI clients.
"""

import json
import queue
import threading
import time
import logging
from typing import Any, Dict, List

logger = logging.getLogger("orchestra.events")


class EventBus:
    """Thread-safe publish/subscribe broker backing FastAPI SSE streams."""

    def __init__(self, max_queue_size: int = 100):
        self._lock = threading.Lock()
        self._subscribers: List[queue.Queue] = []
        self._seq = 0
        self._max_queue_size = max_queue_size

    def subscribe(self) -> queue.Queue:
        """Register a new subscriber queue and return it."""
        q: queue.Queue = queue.Queue(maxsize=self._max_queue_size)
        with self._lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        """Remove a subscriber queue cleanly on disconnect."""
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def emit(self, event_type: str, data: Dict[str, Any] | None = None) -> Dict[str, Any]:
        """Publish an event to every active subscriber without blocking callers."""
        with self._lock:
            self._seq += 1
            event_id = self._seq
            subscribers = list(self._subscribers)

        envelope = {
            "id": event_id,
            "type": event_type,
            "timestamp": time.time(),
            "data": data or {},
        }

        for q in subscribers:
            try:
                q.put_nowait(envelope)
            except queue.Full:
                # Drop oldest buffered event for slow client to prevent blocking backend
                try:
                    q.get_nowait()
                    q.put_nowait(envelope)
                except Exception:
                    pass

        logger.debug(f"[EventBus] Emitted '{event_type}' (#{event_id}) to {len(subscribers)} client(s).")
        return envelope

    @staticmethod
    def format_sse(envelope: Dict[str, Any]) -> str:
        """Format an event envelope as an RFC 8895 Server-Sent Event frame."""
        event_id = envelope.get("id", "")
        event_type = envelope.get("type", "message")
        payload = json.dumps(envelope, ensure_ascii=False)
        return f"id: {event_id}\nevent: {event_type}\ndata: {payload}\n\n"

    @property
    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscribers)


# Global singleton event bus
event_bus = EventBus()

