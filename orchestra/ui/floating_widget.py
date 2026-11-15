"""
OrchestraAI — Main Floating Companion Desktop Widget
=====================================================
Clean orchestrator uniting:
  - CharacterStageWidget (J.A.R.V.I.S. HUD / DARKI WebPs / Anime Sprites)
  - CharacterSwitcherPopup (1-click persona switcher & customization)
  - ChatBubblePopup (themed quick chat & inline controls)
  - SpeechCalloutBubble (compact HUD callout)
  - BackendEventListener (live SSE sync from FastAPI)
"""

import base64
from collections import deque
import json
import logging
import re
import threading
import time
from typing import Any, Dict, List, Optional
import requests

from PyQt6.QtCore import Qt, QPoint, QTimer, QThread, pyqtSignal
from PyQt6.QtGui import QCursor
from PyQt6.QtWidgets import QVBoxLayout, QWidget

from .character_stage import CharacterStageWidget
from .character_switcher import CharacterSwitcherPopup
from .chat_popup import ChatBubblePopup, _clean_user_display_text
from .desktop_canvas_overlay import DesktopCanvasOverlay, capture_loop_region_base64
from .dialogs import AppFallbackWizard, ReviewDialog, SettingsDialog, parse_edited_fields
from .dpi_utils import API_BASE, clamp_to_available_geometry, get_screen_for_point
from .guide_runner import GuideRunner
from .overlay_manager import FloatingOverlayManager
from .pixel_theme import DEFAULT_PALETTE, resolve_theme_palette
from .speech_callout import SpeechCalloutBubble
from .sse_client import BackendEventListener
from .top_timer_hud import TopTimerHUD
from ..voice.sound_cues import play_ui_cue

logger = logging.getLogger("orchestra.ui.widget")


class ChatWorker(QThread):
    """Consumes /api/chat/stream (splitting text vs widgets), with /api/chat JSON fallback."""

    meta_received = pyqtSignal(dict)
    text_delta = pyqtSignal(str)
    widget_received = pyqtSignal(dict)
    walkthrough_received = pyqtSignal(dict)
    finished = pyqtSignal(dict)
    error = pyqtSignal(str)

    def __init__(
        self,
        prompt: str,
        provider_override: str = "",
        character_id: str = "",
        image_base64: Optional[str] = None,
    ):
        super().__init__()
        self.prompt = prompt
        self.provider_override = provider_override
        self.character_id = character_id
        self.image_base64 = image_base64

    def _consume_sse(self, resp):
        event_name = "message"
        data_lines: List[str] = []
        accumulated = ""
        latest_meta: Dict[str, Any] = {}
        done_payload: Optional[Dict[str, Any]] = None

        def _flush():
            nonlocal event_name, data_lines, accumulated, latest_meta, done_payload
            if not data_lines:
                event_name = "message"
                return False
            raw = "\n".join(data_lines)
            data_lines = []
            try:
                payload = json.loads(raw)
            except Exception:
                event_name = "message"
                return False
            if event_name == "meta" and isinstance(payload, dict):
                latest_meta = payload
                self.meta_received.emit(payload)
            elif event_name == "text" and isinstance(payload, dict):
                delta = payload.get("delta", "")
                if delta:
                    accumulated += delta
                    self.text_delta.emit(delta)
            elif event_name == "tool_call" and isinstance(payload, dict):
                if w := payload.get("widget"):
                    self.widget_received.emit(w)
                if wt := payload.get("walkthrough"):
                    self.walkthrough_received.emit(wt)
            elif event_name == "done" and isinstance(payload, dict):
                done_payload = {**latest_meta, **payload}
                self.finished.emit(done_payload)
                event_name = "message"
                return True
            elif event_name == "error" and isinstance(payload, dict):
                self.error.emit(payload.get("content") or payload.get("message") or "Streaming error.")
                event_name = "message"
                return True
            event_name = "message"
            return False

        for line in resp.iter_lines(decode_unicode=True):
            if line is None:
                continue
            if line == "":
                if _flush():
                    return
                continue
            if line.startswith(":"):
                continue
            if line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
        if not _flush() and done_payload is None:
            self.finished.emit({**latest_meta, "content": accumulated})

    def run(self):
        try:
            payload: Dict[str, Any] = {
                "prompt": self.prompt,
                "provider_override": self.provider_override,
                "client_source": "desktop",
            }
            if self.character_id:
                payload["character_id"] = self.character_id
            if self.image_base64:
                payload["image_base64"] = self.image_base64

            with requests.post(f"{API_BASE}/api/chat/stream", json=payload, stream=True, timeout=(5, 60)) as resp:
                if resp.status_code in (404, 405):
                    resp = requests.post(f"{API_BASE}/api/chat", json=payload, timeout=60)
                if resp.status_code == 200:
                    ctype = (resp.headers.get("Content-Type") or "").lower()
                    if "text/event-stream" in ctype:
                        self._consume_sse(resp)
                    else:
                        data = resp.json()
                        for w in data.get("widgets") or ():
                            self.widget_received.emit(w)
                        if wt := data.get("walkthrough"):
                            self.walkthrough_received.emit(wt)
                        self.finished.emit(data)
                else:
                    detail = ""
                    try:
                        data = resp.json()
                        detail = data.get("detail") or data.get("content") or ""
                    except Exception:
                        detail = resp.text[:200] if resp.text else ""
                    if resp.status_code == 500:
                        err_msg = "My brain hit a temporary hiccup processing that. Give it another shot in a moment!"
                    elif detail:
                        err_msg = f"Server issue ({resp.status_code}): {detail}"
                    else:
                        err_msg = f"Server returned status {resp.status_code}. Check backend console."
                    self.error.emit(err_msg)
        except requests.exceptions.ConnectionError:
            self.error.emit("Could not reach OrchestraAI background server. Ensure it is running.")
        except requests.exceptions.Timeout:
            self.error.emit("Request timed out. The AI model took too long to respond.")
        except Exception as e:
            self.error.emit(f"Connection error: {str(e)}")


class DarkiFloatingWidget(QWidget):
    """Floating transparent companion widget that lives on the Windows desktop."""

    request_full_chat = pyqtSignal()
    request_voice_listen = pyqtSignal()
    ptt_started = pyqtSignal()
    ptt_stopped = pyqtSignal()
    speak_requested = pyqtSignal(str)
    character_changed = pyqtSignal(dict)
    _character_payload_ready = pyqtSignal(dict)

    def __init__(self, silent_start: bool = False):
        super().__init__()
        self._silent_start = bool(silent_start)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(200, 280)

        cursor_pos = QCursor.pos()
        screen = get_screen_for_point(cursor_pos)
        if screen:
            geom = screen.availableGeometry()
            self.move(geom.right() - 210, geom.bottom() - 290)

        self._drag_pos = None
        self._press_global_pos: Optional[QPoint] = None
        self._is_dragging = False
        self._popup_was_open_on_press = False
        self._cached_screen_geom = None
        self._worker: Optional[ChatWorker] = None
        self._tray_icon = None
        self._next_command_force_speak = False
        self._force_speak_turn = False
        self._characters_cache: List[Dict] = []
        self._active_character: Dict[str, Any] = {
            "id": "darki",
            "name": "DARKI",
            "role_badge": "Fun & Creative",
            "render_mode": "webp",
            "theme": {"accent": "#F97316"},
        }

        self._setup_ui()
        self._character_payload_ready.connect(self._on_character_payload)
        self._init_child_widgets()

        QTimer.singleShot(350, self._sync_characters_from_server)
        if self._silent_start:
            self.robot.set_state("idle")
        else:
            self.robot.set_state("greeting")
            QTimer.singleShot(650, self._speak_startup_greeting)
            QTimer.singleShot(4500, lambda: self.robot.set_state("idle"))

    def _init_child_widgets(self):
        self.chat_popup = ChatBubblePopup()
        self.chat_popup.send_payload.connect(self._handle_chat_payload)
        self.chat_popup.open_full_chat.connect(self.request_full_chat.emit)
        self.chat_popup.cancel_task.connect(self._handle_task_cancelled)
        self.chat_popup.trigger_voice.connect(self.request_voice_listen.emit)
        self.chat_popup.ptt_pressed.connect(self._on_ptt_pressed)
        self.chat_popup.ptt_released.connect(self._on_ptt_released)
        self.chat_popup.switch_character_requested.connect(self._open_character_switcher)
        self.chat_popup.settings_requested.connect(self._open_settings_dialog)

        self.switcher_popup = CharacterSwitcherPopup(parent=self)
        self.switcher_popup.character_switched.connect(self._on_character_payload)
        self.switcher_popup.dismissed.connect(self._on_switcher_dismissed)
        self.switcher_popup.customize_finished.connect(self._on_switcher_customize_finished)

        self.speech_callout = SpeechCalloutBubble()
        self.speech_callout.expand_requested.connect(self._expand_from_callout)
        self.speech_callout.option_selected.connect(self.submit_command)

        self.overlay_manager = FloatingOverlayManager(parent=self)
        self.overlay_manager.action_triggered.connect(self.submit_command)
        self._desktop_canvas = DesktopCanvasOverlay(accent_hex=DEFAULT_PALETTE["accent"])
        self._desktop_canvas.loop_snapped.connect(self._on_loop_snapped)
        self._guide_runner = GuideRunner(
            self._desktop_canvas,
            self.overlay_manager,
            accent_hex=DEFAULT_PALETTE["accent"],
            parent=self,
        )
        self.top_timer = TopTimerHUD(parent=None)
        self._voice_session = None
        self._pending_circle_image_b64: Optional[str] = None
        self._pending_circle_ts: float = 0.0
        self._callout_side: str = "left"

        # 50ms RMS waveform timer: runs ONLY while Alt+S / PTT is active (0% idle CPU)
        self._mic_level_timer = QTimer(self)
        self._mic_level_timer.setInterval(50)
        self._mic_level_timer.timeout.connect(self._poll_mic_audio_level)

        self._seen_widget_ids: deque[str] = deque(maxlen=64)
        self._stream_text_buf = ""
        self._stream_model_used = ""
        self._recent_proactive_alerts: dict[str, float] = {}

        self._sse_listener = BackendEventListener(api_base=API_BASE)
        self._sse_listener.connected.connect(self._on_sse_connected)
        self._sse_listener.character_changed.connect(self._on_character_payload)
        self._sse_listener.proactive_alert.connect(self._on_proactive_alert)
        self._sse_listener.ui_action.connect(self._on_sse_ui_action)
        self._sse_listener.start()

    def set_voice_session(self, session):
        """Attach LiveVoiceSession reference so HUD reads live RMS audio levels safely."""
        self._voice_session = session

    def _poll_mic_audio_level(self):
        sess = getattr(self, "_voice_session", None)
        stt = getattr(sess, "stt", None) if sess is not None else None
        lvl = float(getattr(stt, "current_audio_level", 0.0)) if stt is not None else 0.0
        if hasattr(self, "speech_callout") and self.speech_callout.isVisible():
            self.speech_callout.set_audio_level(lvl)
        if hasattr(self, "chat_popup") and self.chat_popup.isVisible():
            if hasattr(self.chat_popup, "waveform_pill") and self.chat_popup.waveform_pill:
                self.chat_popup.waveform_pill.set_audio_level(lvl)

    def _on_loop_snapped(self, _points, _bbox):
        play_ui_cue("snap")

    def show_transcribing_state(self):
        """Show 3-dot TRANSCRIBING... morph in callout when Alt+S releases."""
        if not self.chat_popup.isVisible():
            self.speech_callout.show_transcribing(self._active_character.get("name", "DARKI"))
            self._position_speech_callout()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(5, 5, 5, 0)
        layout.setAlignment(Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignHCenter)

        self.robot = CharacterStageWidget(size=150, parent=self)
        self.robot.setCursor(QCursor(Qt.CursorShape.OpenHandCursor))
        layout.addWidget(self.robot)

    # --- Character Sync & Switching ---
    def _dispatch_character_request(self, method: str, json_body: Optional[dict] = None, timeout: float = 2.5):
        def _run():
            try:
                fn = requests.post if method == "POST" else requests.get
                kwargs = {"timeout": timeout}
                if json_body is not None:
                    kwargs["json"] = json_body
                resp = fn(f"{API_BASE}/api/character", **kwargs)
                if resp.status_code == 200:
                    data = resp.json()
                    if not getattr(self, "_cleaned_up", False):
                        try:
                            self._character_payload_ready.emit(data)
                        except RuntimeError:
                            pass
            except Exception:
                pass
        threading.Thread(target=_run, daemon=True).start()

    def _sync_characters_from_server(self):
        self._dispatch_character_request("GET", timeout=2.5)

    def _on_sse_connected(self, data: dict):
        active = data.get("active_character")
        if active:
            self._apply_character_profile(active)
        self._sync_characters_from_server()

    def _focus_popup(self):
        self.chat_popup.set_auto_close_suppressed(False)
        if self.chat_popup.isVisible():
            self.chat_popup.raise_()
            self.chat_popup.activateWindow()
            self.chat_popup.input_field.setFocus()

    def _on_character_payload(self, data: dict):
        if getattr(self, "_cleaned_up", False):
            return
        if "characters" in data and isinstance(data["characters"], list):
            self._characters_cache = data["characters"]
        if active := (data.get("active") or data.get("active_character")):
            self._apply_character_profile(active)
        self._focus_popup()

    def _apply_character_profile(self, profile: Dict[str, Any]):
        self._active_character = profile
        pal = resolve_theme_palette(profile)
        self.robot.set_character(profile)
        self.chat_popup.apply_character_theme(profile)
        self.speech_callout.apply_character_theme(profile)
        if hasattr(self, "overlay_manager"):
            self.overlay_manager.apply_character_theme({"theme": {"accent": pal["accent"]}})
        if getattr(self, "_guide_runner", None) is not None:
            self._guide_runner.set_accent(pal["accent"])
        if hasattr(self, "_desktop_canvas") and self._desktop_canvas:
            self._desktop_canvas.set_accent(pal["accent"])
        if self._tray_icon:
            try:
                self._tray_icon.setToolTip(f"{profile.get('name', 'DARKI')} — {profile.get('role_badge', 'Companion')}")
            except Exception:
                pass
        self.character_changed.emit(profile)

    def switch_character_by_id(self, character_id: str):
        """Programmatic switch (used by Tray menu or external triggers)."""
        self._dispatch_character_request("POST", {"character_id": character_id}, timeout=5.0)

    def _ensure_characters_loaded(self):
        if not self._characters_cache:
            try:
                resp = requests.get(f"{API_BASE}/api/character", timeout=2)
                if resp.status_code == 200:
                    data = resp.json()
                    self._characters_cache = data.get("characters", [])
                    if data.get("active"):
                        self._active_character = data["active"]
            except Exception:
                pass
        if not self._characters_cache:
            try:
                from orchestra.characters.registry import BUILTIN_CHARACTERS
                self._characters_cache = [c.to_dict() for c in BUILTIN_CHARACTERS.values()]
            except Exception:
                pass

    def _open_character_switcher(self):
        self._ensure_characters_loaded()
        if not self._characters_cache:
            return

        self.switcher_popup.load_and_render(
            self._characters_cache,
            self._active_character.get("id", "darki"),
        )
        sw_w = self.switcher_popup.width()
        sw_h = self.switcher_popup.sizeHint().height()
        if self.chat_popup.isVisible():
            target_x = self.chat_popup.x() + 18
            target_y = self.chat_popup.y() + 48
        else:
            target_x = self.x() + (self.width() - sw_w) // 2
            target_y = self.y() + 80 - sw_h
        clamped = clamp_to_available_geometry(QPoint(target_x, target_y), self.switcher_popup.sizeHint())
        self.switcher_popup.move(clamped)
        self.chat_popup.set_auto_close_suppressed(True)
        self.switcher_popup.show()
        self.switcher_popup.raise_()

    def _on_switcher_dismissed(self, was_intentional: bool):
        if was_intentional:
            return
        QTimer.singleShot(15, self._finish_passive_switcher_close)

    def _finish_passive_switcher_close(self):
        if self.switcher_popup.isVisible():
            return
        if not self.chat_popup.isVisible() or self.chat_popup.frameGeometry().contains(QCursor.pos()):
            self._focus_popup()
        else:
            self.chat_popup.set_auto_close_suppressed(False)
            self.chat_popup.hide()

    def _on_switcher_customize_finished(self):
        self._focus_popup()

    def _clear_popup_chat_history(self):
        self.chat_popup.clear_history_display()
        self.speech_callout.hide()

    def _open_settings_dialog(self):
        self._ensure_characters_loaded()
        self.chat_popup.set_auto_close_suppressed(True)
        dlg = SettingsDialog(active_character=self._active_character, characters=self._characters_cache, parent=self)
        dlg.character_switched.connect(self._on_character_payload)
        dlg.open_dashboard_requested.connect(self.request_full_chat.emit)
        dlg.clear_chat_requested.connect(self._clear_popup_chat_history)
        try:
            dlg.exec()
        finally:
            if dlg._opened_dashboard:
                self.chat_popup.set_auto_close_suppressed(False)
                self.chat_popup.hide()
            else:
                self._focus_popup()

    def _on_proactive_alert(self, payload: dict):
        title = str(payload.get("title") or payload.get("sender") or "Reminder").strip()
        body = str(payload.get("body") or payload.get("spoken_text") or "").strip()
        if not body and not title:
            return

        now = time.time()
        # Clean alert cache (> 120s)
        self._recent_proactive_alerts = {
            k: t for k, t in self._recent_proactive_alerts.items() if now - t < 120.0
        }

        # Deduplicate alerts within 60s
        norm_key = f"{title.lower()}::{body.lower()}"
        if norm_key in self._recent_proactive_alerts:
            return
        self._recent_proactive_alerts[norm_key] = now

        self.chat_popup.show_proactive_banner(title, body)
        if not self.chat_popup.isVisible():
            if title.lower() == body.lower() or not body:
                callout_msg = f"🔔 {title}"
            elif body.lower().startswith(title.lower()):
                callout_msg = f"🔔 {body}"
            else:
                callout_msg = f"🔔 {title}: {body}" if title else f"🔔 {body}"
            self.speech_callout.show_message(callout_msg)
            self._position_speech_callout()

    def enterEvent(self, event):
        # All companion actions live inside ChatBubblePopup; do not pop up hover capsule on hover.
        super().enterEvent(event)

    def leaveEvent(self, event):
        super().leaveEvent(event)

    # --- Startup Greeting ---
    def _speak_startup_greeting(self):
        from orchestra.config import settings

        if not getattr(settings, "voice_enabled", False):
            return

        def _speak():
            try:
                from orchestra.voice.tts_engine import TTSEngine
                from orchestra.assistant.morning_briefing import MorningBriefing

                if not getattr(settings, "voice_enabled", False):
                    return

                prof = self._active_character
                tts = TTSEngine(
                    voice_name=prof.get("kokoro_voice", "af_heart"),
                    edge_voice=prof.get("edge_voice") or settings.voice_name or "en-US-GuyNeural",
                )
                user_name = getattr(settings, "user_name", None) or "Suyash"
                briefing = MorningBriefing(user_name=user_name)

                if briefing.should_trigger_briefing():
                    script = briefing.generate_briefing_text()
                    briefing.mark_briefing_done()
                    tts.speak_text(script)
                else:
                    from datetime import datetime
                    hr = datetime.now().hour
                    period = "morning" if hr < 12 else ("afternoon" if hr < 17 else "evening")
                    tmpl = prof.get("greeting_template") or "Hi {user}! {name} is online and ready."
                    msg = tmpl.format(
                        user=user_name,
                        name=prof.get("name", "DARKI"),
                        period=period,
                        period_lower=f"this {period}",
                    )
                    tts.speak_text(msg)
            except Exception:
                pass
        threading.Thread(target=_speak, daemon=True).start()

    def _handle_task_cancelled(self):
        if self._worker and self._worker.isRunning():
            self._worker.requestInterruption()
            self._worker.terminate()
            self._worker.wait(500)
            self._worker = None
        self.speech_callout.hide()
        self.robot.set_state("idle")

    def set_tray_icon(self, tray_icon):
        self._tray_icon = tray_icon

    # --- Drag Handling ---
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._popup_was_open_on_press = (
                self.chat_popup.isVisible() or self.chat_popup.was_auto_closed_recently(0.35)
            )
            global_pt = event.globalPosition().toPoint()
            self._press_global_pos = global_pt
            self._drag_pos = global_pt - self.frameGeometry().topLeft()
            self._is_dragging = False
            self.robot.setCursor(QCursor(Qt.CursorShape.ClosedHandCursor))
            screen = get_screen_for_point(global_pt)
            self._cached_screen_geom = screen.availableGeometry() if screen else None
            event.accept()

    def mouseMoveEvent(self, event):
        if self._drag_pos and event.buttons() == Qt.MouseButton.LeftButton:
            global_pt = event.globalPosition().toPoint()
            if not self._is_dragging:
                if self._press_global_pos is None or (global_pt - self._press_global_pos).manhattanLength() < 6:
                    event.accept()
                    return
                self._is_dragging = True
                self.chat_popup.hide()
            new_pos = global_pt - self._drag_pos
            if self._cached_screen_geom:
                geom = self._cached_screen_geom
                cx = max(geom.left(), min(new_pos.x(), geom.right() - self.width()))
                cy = max(geom.top(), min(new_pos.y(), geom.bottom() - self.height()))
                self.move(cx, cy)
            else:
                self.move(new_pos)
            if self.chat_popup.isVisible():
                self._position_popup()
            if self.speech_callout.isVisible():
                self._position_speech_callout()
            event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.robot.setCursor(QCursor(Qt.CursorShape.OpenHandCursor))
            if not self._is_dragging:
                if self._popup_was_open_on_press:
                    self.chat_popup.hide()
                else:
                    self._toggle_popup()
            self._popup_was_open_on_press = False
            self._drag_pos = None
            self._press_global_pos = None
            self._is_dragging = False
            self._cached_screen_geom = None
            event.accept()

    def _toggle_popup(self):
        if self.chat_popup.isVisible():
            self.chat_popup.hide()
        else:
            self.activate_popup()

    def activate_popup(self, prefill_text: str = ""):
        """Show, raise, and focus the chat popup (single canonical implementation)."""
        self.speech_callout.hide()
        self.chat_popup.set_auto_close_suppressed(False)
        if not self.chat_popup.chat_history:
            self.chat_popup.load_recent_history()
        self._position_popup()
        if not self.chat_popup.isVisible():
            play_ui_cue("open")
            self.chat_popup.show()
        self.chat_popup.raise_()
        self.chat_popup.activateWindow()
        if prefill_text:
            self.chat_popup.input_field.setText(prefill_text)
        self.chat_popup.input_field.setFocus()

    def submit_command(self, text: str):
        """Programmatically submit a voice or external command (preserving any attached or circled image)."""
        if not text or not text.strip():
            self._next_command_force_speak = False
            return
        pending_img = self.chat_popup.consume_attached_image()
        if not pending_img and getattr(self, "_pending_circle_image_b64", None):
            if (time.monotonic() - getattr(self, "_pending_circle_ts", 0.0)) <= 12.0:
                pending_img = self._pending_circle_image_b64
            self._pending_circle_image_b64 = None
        clean_disp = _clean_user_display_text(text)
        display_text = f"🖼️ [Attached Image]\n{clean_disp}" if pending_img else clean_disp
        self.chat_popup.chat_history.append({"sender": "user", "text": display_text, "time": time.strftime("%H:%M")})
        self.chat_popup._update_chat_display()
        self._handle_chat(text, image_base64=pending_img)

    def submit_voice_command(self, text: str):
        """Submit a spoken PTT/voice command and always speak the reply back alongside HUD text."""
        if not text or not text.strip():
            return
        self._next_command_force_speak = True
        self.submit_command(text)

    # --- Companion Visibility Toggle (Alt+R / Tray / Summon) ---
    def show_robot_on_cursor_monitor(self):
        """Place the floating robot mascot onto the active cursor monitor and raise it."""
        screen = get_screen_for_point(QCursor.pos())
        if screen:
            geom = screen.availableGeometry()
            target = QPoint(geom.right() - self.width() - 10, geom.bottom() - self.height() - 10)
            self.move(clamp_to_available_geometry(target, self.size()))
        if not self.isVisible():
            self.show()
        self.raise_()
        if self.speech_callout.isVisible():
            self._position_speech_callout()

    def hide_robot_cleanly(self):
        """Hide the floating robot and all child popups/bubbles cleanly back into the tray."""
        for child_name in ("chat_popup", "speech_callout", "switcher_popup"):
            child = getattr(self, child_name, None)
            if child is not None:
                try:
                    child.hide()
                except Exception:
                    pass
        if hasattr(self, "overlay_manager") and self.overlay_manager:
            try:
                self.overlay_manager.close_all()
            except Exception:
                pass
        if hasattr(self, "_desktop_canvas") and self._desktop_canvas:
            try:
                self._desktop_canvas.clear_trail()
                self._desktop_canvas.clear_walkthrough()
            except Exception:
                pass
        if hasattr(self, "top_timer") and self.top_timer:
            try:
                self.top_timer.dismiss()
            except Exception:
                pass
        if getattr(self, "_guide_runner", None) is not None:
            try:
                self._guide_runner.stop()
            except Exception:
                pass
        play_ui_cue("close")
        self.hide()

    def toggle_visibility_on_cursor_monitor(self) -> bool:
        """Toggle between visible floating mascot and clean tray stealth mode."""
        if self.isVisible():
            self.hide_robot_cleanly()
            return False
        play_ui_cue("open")
        self.show_robot_on_cursor_monitor()
        return True

    def _expand_from_callout(self):
        if not self.isVisible():
            self.show_robot_on_cursor_monitor()
        self.activate_popup()

    # --- Push-to-Talk & Simultaneous Circle-to-Ask Controls ---
    def _on_ptt_pressed(self):
        self.begin_external_ptt()
        self.ptt_started.emit()

    def _on_ptt_released(self):
        self.end_external_ptt()
        self.ptt_stopped.emit()

    def begin_external_ptt(self, hint_text: str = "Listening... speak or circle cursor, release Alt+S"):
        """Enter PTT listening + Circle-to-Ask canvas tracking with live mic RMS waveform."""
        play_ui_cue("listen_start")
        self._pending_circle_image_b64 = None
        self.set_voice_listening_ui(True, is_ptt=True)
        self.robot.set_state("listening")
        if hasattr(self, "_desktop_canvas") and self._desktop_canvas:
            self._desktop_canvas.start_alt_s_tracking()
        if not self.chat_popup.isVisible():
            self.speech_callout.show_listening(self._active_character.get("name", "DARKI"), hint_text=hint_text)
            self._position_speech_callout()
            if hasattr(self, "_mic_level_timer") and not self._mic_level_timer.isActive():
                self._mic_level_timer.start()

    def end_external_ptt(self):
        """Exit active PTT hold; capture circled screenshot if user drew a closed loop."""
        if hasattr(self, "_mic_level_timer") and self._mic_level_timer.isActive():
            self._mic_level_timer.stop()
        self.set_voice_listening_ui(False, is_ptt=False)
        if hasattr(self, "_desktop_canvas") and self._desktop_canvas:
            loop_res = self._desktop_canvas.finish_alt_s_tracking()
            if loop_res is not None and loop_res.is_loop:
                pal = resolve_theme_palette(self._active_character)
                captured_b64 = capture_loop_region_base64(
                    loop_res.loop_points,
                    loop_res.bbox,
                    accent_hex=pal["accent"],
                )
                if captured_b64:
                    self._pending_circle_image_b64 = captured_b64
                    self._pending_circle_ts = time.monotonic()

    def handle_ptt_empty(self):
        """Dismiss stealth listening callout, or attach circled screenshot if user drew silently."""
        circle_img = None
        if getattr(self, "_pending_circle_image_b64", None):
            if (time.monotonic() - getattr(self, "_pending_circle_ts", 0.0)) <= 4.0:
                circle_img = self._pending_circle_image_b64
            self._pending_circle_image_b64 = None

        if circle_img:
            self.robot.set_state("idle")
            if not self.isVisible():
                self.show_robot_on_cursor_monitor()
            self.chat_popup.set_attached_image(circle_img, label="Circled Region")
            self.activate_popup()
            return

        if not (self._worker and self._worker.isRunning()):
            self.robot.set_state("idle")
            if getattr(self.speech_callout, "_is_listening", False):
                self.speech_callout.hide()

    def _handle_chat_payload(self, text: str, img_b64: str):
        # Keep the floating chat popup open until the user clicks outside on the screen
        self._handle_chat(text, image_base64=img_b64 or None)

    def _position_speech_callout(self):
        """Anchor the cyber-HUD callout beside the robot, or above taskbar when robot is hidden in tray."""
        if not self.isVisible():
            screen = get_screen_for_point(QCursor.pos())
            if screen:
                geom = screen.availableGeometry()
                self.speech_callout.set_tail_side("right")
                tx = geom.right() - self.speech_callout.width() - 16
                ty = geom.bottom() - self.speech_callout.height() - 16
                clamped = clamp_to_available_geometry(QPoint(tx, ty), self.speech_callout.size())
                self.speech_callout.move(clamped)
            return

        screen = get_screen_for_point(self.geometry().center())
        callout_w = self.speech_callout.width()
        anchor_y = self.y() + self.height() - int(self.robot.robot_size * 0.52)
        robo_left = self.x() + 18
        robo_right = self.x() + self.width() - 18

        if screen:
            geom = screen.availableGeometry()
            room_right = geom.right() - robo_right
            room_left = robo_left - geom.left()
            hyst = 40  # 40px edge hysteresis prevents flip jitter near monitor center
            if self._callout_side == "left":
                use_left_tail = (room_right + hyst) >= callout_w or (room_right + hyst) >= room_left
            else:
                use_left_tail = room_right >= callout_w + hyst and room_right >= (room_left + hyst)
            if use_left_tail:
                self._callout_side = "left"
                self.speech_callout.set_tail_side("left")
                tx = robo_right - 4
            else:
                self._callout_side = "right"
                self.speech_callout.set_tail_side("right")
                tx = robo_left - callout_w + 4
        else:
            self._callout_side = "left"
            self.speech_callout.set_tail_side("left")
            tx = robo_right - 4

        ty = anchor_y - self.speech_callout.height() // 2
        # Grid-snap target to nearest even integer pixel so 8x8 matrix dots stay sharp
        clamped = clamp_to_available_geometry(QPoint((tx // 2) * 2, (ty // 2) * 2), self.speech_callout.size())
        if not self.speech_callout.underMouse():
            self.speech_callout.move(clamped)

    def _show_callout_if_collapsed(self, text: str, options: Optional[list] = None, is_error: bool = False):
        if not self.chat_popup.isVisible():
            self.speech_callout.show_message(text, options=options, is_error=is_error)
            self._position_speech_callout()

    def _position_popup(self):
        robot_center = self.geometry().center()
        screen = get_screen_for_point(robot_center)
        if not screen:
            self.chat_popup.move(self.pos().x(), self.pos().y() - self.chat_popup.height() + 80)
            return

        geom = screen.availableGeometry()
        popup_w = self.chat_popup.width()
        popup_h = self.chat_popup.height()
        popup_x = self.x() + (self.width() - popup_w) // 2
        robot_head_y = self.y() + 168
        popup_y = robot_head_y - popup_h - 2

        if popup_y < geom.top() + 8:
            if self.y() + self.height() + popup_h <= geom.bottom():
                popup_y = self.y() + self.height() + 6
            else:
                popup_y = geom.top() + 8

        popup_x = max(geom.left() + 10, min(popup_x, geom.right() - popup_w - 10))
        popup_y = max(geom.top() + 8, min(popup_y, geom.bottom() - popup_h - 8))
        self.chat_popup.move(popup_x, popup_y)

    def _spawn_genui_widget(self, widget: Dict[str, Any]):
        if not isinstance(widget, dict) or not hasattr(self, "overlay_manager"):
            return
        w_id = str(widget.get("id") or "")
        if w_id and w_id in self._seen_widget_ids:
            return
        if w_id:
            self._seen_widget_ids.append(w_id)
        self.overlay_manager.spawn_widget(widget, anchor_pos=self.geometry().center())

    def _start_walkthrough(self, payload: dict):
        if getattr(self, "_guide_runner", None) is not None and isinstance(payload, dict):
            self._guide_runner.start_walkthrough(payload)

    def start_top_timer(self, timer_data: dict):
        """Displays the ultra-smooth Dynamic Island countdown timer HUD pinned at the top center of the screen."""
        if not isinstance(timer_data, dict):
            return
        title = timer_data.get("title") or "TIMER"
        duration = float(timer_data.get("duration") or 60.0)
        target_ts = float(timer_data.get("target_timestamp") or (time.time() + duration))
        if hasattr(self, "top_timer") and self.top_timer:
            self.top_timer.start_timer(title=title, duration_seconds=duration, target_timestamp=target_ts)

    def _on_sse_ui_action(self, payload: dict):
        if not isinstance(payload, dict):
            return
        action = payload.get("action")
        if action == "render_widget" and payload.get("widget"):
            self._spawn_genui_widget(payload["widget"])
        elif action == "guide_walkthrough" and payload.get("walkthrough"):
            self._start_walkthrough(payload["walkthrough"])
        elif action == "summon_robot":
            self.show_robot_on_cursor_monitor()
        elif action == "open_full_chat":
            self.request_full_chat.emit()
        elif action in ("start_timer", "countdown_timer"):
            self.start_top_timer(payload.get("timer") or payload)

    def _on_stream_meta(self, meta: dict):
        self._stream_model_used = (meta or {}).get("model_used", "")

    def _on_stream_text_delta(self, delta: str):
        if not delta:
            return
        self._stream_text_buf += delta
        if self.chat_popup.isVisible() and not self._stream_text_buf.startswith("PENDING_"):
            self.chat_popup.set_streaming_text(self._stream_text_buf, model_used=self._stream_model_used)

    # --- Chat Handling ---
    def _handle_chat(self, text: str, image_base64: Optional[str] = None):
        self._force_speak_turn = bool(getattr(self, "_next_command_force_speak", False))
        self._next_command_force_speak = False
        self.robot.set_state("thinking")
        self.chat_popup.set_loading(True)
        self._stream_text_buf = ""
        self._stream_model_used = ""
        if not self.chat_popup.isVisible():
            self.speech_callout.show_thinking(self._active_character.get("name", "DARKI"))
            self._position_speech_callout()

        self._worker = ChatWorker(
            prompt=text,
            character_id=self._active_character.get("id", ""),
            image_base64=image_base64,
        )
        self._worker.meta_received.connect(self._on_stream_meta)
        self._worker.text_delta.connect(self._on_stream_text_delta)
        self._worker.widget_received.connect(self._spawn_genui_widget)
        self._worker.walkthrough_received.connect(self._start_walkthrough)
        self._worker.finished.connect(self._on_chat_response)
        self._worker.error.connect(self._on_chat_error)
        self._worker.start()

    @staticmethod
    def _decode_b64_text(raw: str) -> str:
        try:
            return base64.b64decode(raw).decode("utf-8") if raw else ""
        except Exception:
            return raw

    @staticmethod
    def _post_json(endpoint: str, payload: dict, timeout: int = 30) -> dict:
        resp = requests.post(f"{API_BASE}{endpoint}", json=payload, timeout=timeout)
        try:
            data = resp.json()
        except Exception:
            data = {}
        if not resp.ok or (isinstance(data, dict) and data.get("success") is False):
            err = data.get("detail") or data.get("error") or resp.text[:200] or f"HTTP {resp.status_code}"
            raise RuntimeError(err)
        return data if isinstance(data, dict) else {}

    def _handle_pending_action(self, content: str) -> bool:
        if content.startswith(("PENDING_TERMINAL_COMMAND:", "PENDING_SANDBOX_CODE:")):
            is_term = content.startswith("PENDING_TERMINAL_COMMAND:")
            parts = content.split(":", 2)
            code_or_cmd = self._decode_b64_text(parts[1] if len(parts) > 1 else "")
            reasoning = parts[2] if len(parts) > 2 else ""
            if is_term:
                self._show_review("Terminal Command", f"Command: {code_or_cmd}\n\nReasoning: {reasoning}", code_or_cmd, "terminal")
            else:
                self._show_review("Python Execution", f"Code:\n{code_or_cmd}\n\nReasoning: {reasoning}", code_or_cmd, "sandbox")
            return True

        pipe_handlers = {
            "PENDING_EMAIL_SEND:": (2, ["", "", ""], "Send Email", "email", lambda p: f"To: {p[0]}\nSubject: {p[1]}\n\n{p[2]}"),
            "PENDING_MEETING_SCHEDULE:": (4, ["", "", "", "60", ""], "Schedule Meeting", "meeting_schedule", lambda p: (
                f"Subject: {p[0]}\nDate: {p[1]}\nTime: {p[2]}\nDuration: {p[3] or '60'} minutes\n\nBody: {p[4]}"
            )),
            "PENDING_REMINDER_SET:": (2, ["", "", ""], "Set Reminder", "reminder_set", lambda p: f"Message: {p[0]}\nDate: {p[1]}\nTime: {p[2]}"),
        }
        for prefix, (max_splits, defaults, title, action_type, fmt) in pipe_handlers.items():
            if content.startswith(prefix):
                parts = (content.split(":", 1)[1].split("|", max_splits) + defaults)[: len(defaults)]
                if action_type == "meeting_schedule" and not parts[3]:
                    parts[3] = "60"
                self._show_review(title, fmt(parts), "|".join(parts), action_type)
                return True

        if content.startswith("PENDING_FILE_DELETE:"):
            filepath = content.split(":", 1)[1]
            self._show_review("Delete File", filepath, filepath, "file_delete")
            return True

        if content.startswith("PENDING_APP_INSTALL:"):
            parts = content.split(":", 3)
            self._show_app_fallback_wizard(*(parts[i] if i < len(parts) else d for i, d in ((1, "Unknown"), (2, ""), (3, ""))))
            return True

        return False

    def _speak_reply_if_needed(self, content: str, force_speak: bool):
        try:
            from orchestra.config import settings
            if not (settings.voice_enabled or force_speak) or content.startswith("PENDING_"):
                return
            spoken = re.sub(r"<ui_widget\b[^>]*>[\s\S]*?</ui_widget\s*>", "", content, flags=re.IGNORECASE)
            spoken = re.sub(r"```[\s\S]*?```", "", spoken)
            spoken = re.sub(r"https?://\S+", "", spoken)
            spoken = re.sub(r"[\*\_`#]", "", spoken).strip()
            if not spoken:
                return
            if force_speak:
                if len(spoken) > 450:
                    cut = spoken[:450]
                    for sep in (". ", "! ", "? "):
                        idx = cut.rfind(sep)
                        if idx >= 120:
                            cut = cut[: idx + 1]
                            break
                    else:
                        cut = cut.rsplit(" ", 1)[0].rstrip() + "..."
                    spoken = cut
                self.speak_requested.emit(spoken)
            elif len(spoken) <= 300:
                self.speak_requested.emit(spoken)
        except Exception:
            pass

    def _on_chat_response(self, data: dict):
        force_speak = bool(getattr(self, "_force_speak_turn", False))
        self._force_speak_turn = False
        self.chat_popup.set_loading(False)
        for w in data.get("widgets") or ():
            self._spawn_genui_widget(w)
        if wt := data.get("walkthrough"):
            self._start_walkthrough(wt)
        if timer_data := data.get("timer"):
            self.start_top_timer(timer_data)
        content = data.get("content", "No response.")

        if self._handle_pending_action(content):
            self.speech_callout.hide()
            self.robot.set_state("idle")
            return

        options = data.get("options", [])
        api_alert = data.get("api_alert")
        if api_alert and not content.startswith("⚠️"):
            content = f"⚠️ {api_alert}\n\n{content}"
        self.chat_popup.set_response(content, options=options, model_used=data.get("model_used", ""))
        self._show_callout_if_collapsed(content, options=options)
        self.robot.set_state("success")

        self._speak_reply_if_needed(content, force_speak=force_speak)

        QTimer.singleShot(2500, lambda: self.robot.set_state("idle"))

    def set_voice_listening_ui(self, is_listening: bool, is_ptt: bool = False):
        if hasattr(self, "chat_popup"):
            self.chat_popup.set_voice_listening_ui(is_listening, is_ptt=is_ptt)

    def _show_app_fallback_wizard(self, app_name: str, orig_action: str, orig_data_encoded: str):
        try:
            status_data = requests.get(f"{API_BASE}/api/system/check_app", params={"app_name": app_name}, timeout=10).json()
        except Exception:
            status_data = {"installed": False, "app_name": app_name, "winget_id": None, "web_fallback": None, "store_query": app_name}

        wizard = AppFallbackWizard(
            app_name=status_data.get("app_name", app_name),
            winget_id=status_data.get("winget_id"),
            web_fallback=status_data.get("web_fallback"),
            store_query=status_data.get("store_query"),
            companion_name=self._active_character.get("name", "DARKI"),
            parent=self,
        )
        self.chat_popup.set_auto_close_suppressed(True)
        try:
            wizard.exec()
        finally:
            self.chat_popup.set_auto_close_suppressed(False)

        orig_data = {}
        if orig_data_encoded:
            try:
                orig_data = json.loads(self._decode_b64_text(orig_data_encoded))
            except Exception as e:
                logger.error(f"Failed to decode orig_data: {e}")

        if wizard.choice == AppFallbackWizard.CHOICE_INSTALL:
            self.chat_popup.set_response(f"✓ '{app_name}' installed successfully. Retrying action...")
            self._execute_fallback_action(orig_action, orig_data)
        elif wizard.choice == AppFallbackWizard.CHOICE_CANCEL:
            self.chat_popup.set_response("Canceled.")
        else:
            self._run_wizard_fallback_choice(wizard.choice, status_data, app_name, orig_action, orig_data)

    def _run_wizard_fallback_choice(self, choice: str, status_data: dict, app_name: str, orig_action: str, orig_data: dict):
        import urllib.parse
        import webbrowser

        try:
            if choice == AppFallbackWizard.CHOICE_STORE:
                webbrowser.open(f"ms-windows-store://search/?query={status_data.get('store_query', app_name)}")
                self.chat_popup.set_response(f"✓ Opened Microsoft Store search for '{app_name}'.")
            elif choice == AppFallbackWizard.CHOICE_ALTERNATIVE:
                if web_url := status_data.get("web_fallback"):
                    webbrowser.open(web_url)
                    self.chat_popup.set_response(f"✓ Opened web alternative at: {web_url}")
                elif orig_action in ("schedule_meeting", "set_reminder"):
                    is_rem = orig_action == "set_reminder"
                    data = self._post_json("/api/calendar/schedule", {
                        "subject": f"Reminder: {orig_data.get('message', 'Alert')}" if is_rem else orig_data.get("subject", "Meeting"),
                        "date": orig_data.get("date", ""), "time": orig_data.get("time", ""),
                        "duration": 15 if is_rem else int(orig_data.get("duration", 60)),
                        "body": "Reminder calendar entry created as fallback." if is_rem else orig_data.get("body", ""),
                    })
                    self.chat_popup.set_response(data.get("details", "Calendar file created."))
                elif orig_action in ("draft_email", "send_email"):
                    webbrowser.open(
                        f"mailto:{orig_data.get('to', '')}?subject={urllib.parse.quote(orig_data.get('subject', ''))}"
                        f"&body={urllib.parse.quote(orig_data.get('body', ''))}"
                    )
                    self.chat_popup.set_response("✓ Opened default mail client via mailto: fallback.")
                else:
                    self.chat_popup.set_response("No alternative fallback available.")
            elif choice == AppFallbackWizard.CHOICE_FALLBACK:
                if orig_action == "set_reminder":
                    data = self._post_json("/api/calendar/reminder", {k: orig_data.get(k, "") for k in ("message", "date", "time")})
                    self.chat_popup.set_response(data.get("details", "Scheduled native Windows reminder."))
                elif orig_action == "launch_app":
                    data = self._post_json("/api/terminal/execute", {"command": orig_data.get("target", "")}, timeout=60)
                    self.chat_popup.set_response(data.get("formatted_output", "Raw command done."))
                else:
                    self.chat_popup.set_response("No fallback execution handler configured.")
        except Exception as e:
            self.chat_popup.set_response(f"❌ Fallback execution failed: {e}")

    def _execute_fallback_action(self, orig_action: str, orig_data: dict):
        dispatch = {
            "launch_app": ("/api/terminal/execute", {"command": orig_data.get("target", "")}, "formatted_output", "Launched application.", 60),
            "schedule_meeting": (
                "/api/calendar/schedule",
                {
                    "subject": orig_data.get("subject", ""),
                    "date": orig_data.get("date", ""),
                    "time": orig_data.get("time", ""),
                    "duration": int(orig_data.get("duration", 60)),
                    "body": orig_data.get("body", ""),
                },
                "details", "Meeting scheduled.", 30,
            ),
            "set_reminder": (
                "/api/calendar/reminder",
                {"message": orig_data.get("message", ""), "date": orig_data.get("date", ""), "time": orig_data.get("time", "")},
                "details", "Reminder configured.", 30,
            ),
        }
        if orig_action in ("draft_email", "send_email"):
            dispatch[orig_action] = (
                "/api/email/send",
                {"to": orig_data.get("to", ""), "subject": orig_data.get("subject", ""), "body": orig_data.get("body", "")},
                "details", "Email sent.", 30,
            )

        try:
            if orig_action in dispatch:
                endpoint, payload, key, default_msg, timeout = dispatch[orig_action]
                data = self._post_json(endpoint, payload, timeout=timeout)
                self.chat_popup.set_response(data.get(key, default_msg))
            self.robot.set_state("success")
        except Exception as e:
            self.chat_popup.set_response(f"Failed to execute retry action: {e}")
            self.robot.set_state("error")
        QTimer.singleShot(2500, lambda: self.robot.set_state("idle"))

    def _on_chat_error(self, error_msg: str):
        play_ui_cue("error")
        self._force_speak_turn = False
        self.chat_popup.set_loading(False)
        formatted_err = error_msg if error_msg.startswith(("❌", "⚠️")) else f"⚠️ {error_msg}"
        self.chat_popup.set_response(formatted_err)
        self._show_callout_if_collapsed(formatted_err, is_error=True)
        self.robot.set_state("error")
        QTimer.singleShot(2500, lambda: self.robot.set_state("idle"))

    def _dispatch_approved_review(self, action_type: str, command: str, edited_content: str, edited: dict, dialog) -> str:
        if action_type == "terminal":
            return self._post_json("/api/terminal/execute", {"command": edited.get("command") or edited.get("body") or command}, timeout=60).get("formatted_output", "Done.")
        if action_type == "sandbox":
            return self._post_json("/api/sandbox/execute", {"code": edited.get("code") or edited.get("body") or command}, timeout=60).get("formatted_output", "Done.")
        if action_type == "email":
            to_s, subj_s, body_s = command.split("|", 2)
            req_payload = {"to": edited.get("to") or to_s, "subject": edited.get("subject") or subj_s, "body": edited.get("body") or body_s}
            if (smtp := dialog.get_smtp_details()) and smtp.get("smtp_password"):
                req_payload.update({k: smtp[k] for k in ("smtp_server", "smtp_port", "smtp_email", "smtp_password")})
                if smtp.get("save_to_env"):
                    self._save_smtp_to_env(smtp)
            return self._post_json("/api/email/send", req_payload).get("details", "Done.")
        if action_type == "file_delete":
            return self._post_json("/api/files/delete", {"path": edited_content or command}).get("details", "Done.")
        if action_type == "meeting_schedule":
            subj_s, date_s, time_s, dur_s, body_s = command.split("|", 4)
            return self._post_json("/api/calendar/schedule", {
                "subject": edited.get("subject") or subj_s, "date": edited.get("date") or date_s,
                "time": edited.get("time") or time_s, "duration": int(edited.get("duration") or dur_s),
                "body": edited.get("body") or body_s,
            }).get("details", "Done.")
        if action_type == "reminder_set":
            msg_s, date_s, time_s = command.split("|", 2)
            return self._post_json("/api/calendar/reminder", {
                "message": edited.get("message") or msg_s, "date": edited.get("date") or date_s, "time": edited.get("time") or time_s,
            }).get("details", "Done.")
        if action_type == "app_install":
            return self._post_json("/api/system/install_app", {"app_name": command}, timeout=190).get("details", "Done.")
        return "Done."

    def _show_review(self, title: str, content: str, command: str, action_type: str):
        self.chat_popup.set_response(f"⚠️ Review required: {title}")
        self.robot.set_state("approval")
        dialog = ReviewDialog(
            title, content, action_type=action_type,
            companion_name=self._active_character.get("name", "DARKI"), parent=self,
        )
        self.chat_popup.set_auto_close_suppressed(True)
        try:
            dialog.exec()
        finally:
            self.chat_popup.set_auto_close_suppressed(False)
        self.robot.set_state("idle")

        if dialog.was_approved():
            try:
                edited_content = dialog.get_edited_content().strip()
                lines = [l.strip() for l in edited_content.split("\n") if l.strip()]
                known_headers = ("command:", "code:", "message:", "subject:", "to:", "date:", "time:", "duration:")
                if action_type != "file_delete" and lines and not any(lines[0].lower().startswith(h) for h in known_headers):
                    self.chat_popup.show()
                    self._handle_chat(edited_content)
                    return

                msg = self._dispatch_approved_review(action_type, command, edited_content, parse_edited_fields(edited_content), dialog)
                self.chat_popup.set_response(msg)
                self._show_callout_if_collapsed(msg)
                self.robot.set_state("success")
            except Exception as e:
                err_msg = f"❌ Execution failed: {e}"
                self.chat_popup.set_response(err_msg)
                self._show_callout_if_collapsed(err_msg, is_error=True)
                self.robot.set_state("error")
        else:
            self.chat_popup.set_response("❌ Action rejected by user.")
            self._show_callout_if_collapsed("❌ Action rejected by user.")

        QTimer.singleShot(2500, lambda: self.robot.set_state("idle"))

    def _save_smtp_to_env(self, smtp_details: dict):
        try:
            from orchestra.config import PROJECT_ROOT, settings, write_env_updates
            updates = {
                "SMTP_SERVER": str(smtp_details["smtp_server"]),
                "SMTP_PORT": str(smtp_details["smtp_port"]),
                "SMTP_EMAIL": str(smtp_details["smtp_email"]),
                "SMTP_PASSWORD": str(smtp_details["smtp_password"]),
            }
            write_env_updates(PROJECT_ROOT / ".env", updates, sync_os_env=False)
            settings.smtp_server = smtp_details["smtp_server"]
            settings.smtp_port = smtp_details["smtp_port"]
            settings.smtp_email = smtp_details["smtp_email"]
            settings.smtp_password = smtp_details["smtp_password"]
        except Exception as env_err:
            logger.error(f"Failed to update .env: {env_err}")

    def cleanup(self):
        if getattr(self, "_cleaned_up", False):
            return
        self._cleaned_up = True
        try:
            if hasattr(self, "robot") and self.robot:
                self.robot._hover_timer.stop()
                self.robot._blink_timer.stop()
        except Exception:
            pass
        try:
            if self._worker and self._worker.isRunning():
                self._worker.requestInterruption()
                if not self._worker.wait(500):
                    self._worker.terminate()
                    self._worker.wait(500)
                self._worker = None
        except Exception:
            pass
        if hasattr(self, "_mic_level_timer") and self._mic_level_timer:
            self._mic_level_timer.stop()
        if hasattr(self, "overlay_manager") and self.overlay_manager:
            self.overlay_manager.close_all()
        if hasattr(self, "_desktop_canvas") and self._desktop_canvas:
            self._desktop_canvas.clear_trail()
            self._desktop_canvas.clear_walkthrough()
            self._desktop_canvas.close()
        if getattr(self, "_guide_runner", None) is not None:
            try:
                self._guide_runner.stop()
            except Exception:
                pass
        if hasattr(self, "_sse_listener") and self._sse_listener:
            self._sse_listener.stop()
            self._sse_listener.wait(1500)
        if hasattr(self, "switcher_popup") and self.switcher_popup:
            self.switcher_popup.close()
        if hasattr(self, "speech_callout") and self.speech_callout:
            self.speech_callout.close()
        if hasattr(self, "chat_popup") and self.chat_popup:
            self.chat_popup.close()

    def closeEvent(self, event):
        self.cleanup()
        super().closeEvent(event)
