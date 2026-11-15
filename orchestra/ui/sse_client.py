"""
OrchestraAI — Real-Time SSE Client for Desktop Widget
=======================================================
Subscribes to FastAPI's `GET /api/events` Server-Sent Events stream in a
background thread and dispatches Qt signals when characters change, reminders fire,
or proactive assistant alerts arrive.
"""

import json
import logging
import time
import requests
from PyQt6.QtCore import QThread, pyqtSignal

from .dpi_utils import API_BASE

logger = logging.getLogger("orchestra.ui.sse")


class BackendEventListener(QThread):
    """Persistent SSE listener bridging FastAPI events -> Qt GUI thread."""

    connected = pyqtSignal(dict)
    character_changed = pyqtSignal(dict)
    proactive_alert = pyqtSignal(dict)
    reminder_due = pyqtSignal(dict)
    ui_action = pyqtSignal(dict)

    def __init__(self, api_base: str = API_BASE, parent=None):
        super().__init__(parent)
        self.api_base = api_base.rstrip("/")
        self._running = True
        self._active_resp = None

    def stop(self):
        self._running = False
        self.requestInterruption()
        resp = getattr(self, "_active_resp", None)
        if resp is not None:
            try:
                raw = getattr(resp, "raw", None)
                fp = getattr(raw, "_fp", None)
                raw_sock = getattr(getattr(getattr(fp, "fp", None), "raw", None), "_sock", None)
                if raw_sock is not None:
                    raw_sock.close()
            except Exception:
                pass
            try:
                resp.close()
            except Exception:
                pass

    def run(self):
        backoff = 1.0
        while self._running and not self.isInterruptionRequested():
            try:
                with requests.get(
                    f"{self.api_base}/api/events",
                    stream=True,
                    timeout=(3, 25),
                    headers={"Accept": "text/event-stream"},
                ) as resp:
                    self._active_resp = resp
                    try:
                        if resp.status_code != 200:
                            time.sleep(backoff)
                            backoff = min(5.0, backoff * 1.5)
                            continue

                        backoff = 1.0
                        for raw_line in resp.iter_lines(decode_unicode=True):
                            if not self._running or self.isInterruptionRequested():
                                break
                            if not raw_line:
                                continue
                            if raw_line.startswith(":"):
                                continue  # keepalive comment
                            if raw_line.startswith("data:"):
                                payload_str = raw_line[5:].strip()
                                if not payload_str:
                                    continue
                                try:
                                    envelope = json.loads(payload_str)
                                except Exception:
                                    continue
                                self._dispatch_envelope(envelope)
                    finally:
                        self._active_resp = None
            except Exception as e:
                logger.debug(f"SSE listener reconnecting after notice: {e}")
                for _ in range(int(backoff * 5)):
                    if not self._running or self.isInterruptionRequested():
                        return
                    time.sleep(0.2)
                backoff = min(5.0, backoff * 1.5)

    def _dispatch_envelope(self, envelope: dict):
        event_type = envelope.get("type", "")
        data = envelope.get("data") or {}
        if event_type == "connected":
            self.connected.emit(data)
        elif event_type == "character_changed":
            self.character_changed.emit(data)
        elif event_type == "proactive_alert":
            self.proactive_alert.emit(data)
        elif event_type == "reminder_due":
            self.reminder_due.emit(data)
        elif event_type == "ui_action":
            self.ui_action.emit(data)

