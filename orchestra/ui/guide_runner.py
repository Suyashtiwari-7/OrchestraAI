"""
OrchestraAI — Interactive Desktop Walkthrough Runner (`GuideRunner`)
======================================================================
Drives multi-beat on-screen walkthroughs from normalized `guide_walkthrough` payloads:
  1. Keeps a synced `guide_checklist` (Step-Trail Checklist Card) in `FloatingOverlayManager`
  2. Resolves each beat's `target_hint` via:
       - `350ms` settle + up to `4 × 400ms` UIA fuzzy match (`uia_explorer.get_clickable_elements`)
       - Automatic fallback to `POST /api/vision/locate_target` (Vision crop / WinRT OCR)
       - DPI normalization from physical screen pixels -> logical PyQt6 coordinates
  3. Renders Bayer 4x4 spotlight cutout, focus mark, `[N]` badge, label chip & Bezier ghost cursor
     on `DesktopCanvasOverlay` + clickable `GuideCaptionPill` (`Done / Next →`, `✕ Stop`)
  4. Runs 60Hz `GetCursorPos` / `VK_LBUTTON` / `VK_ESCAPE` polling ONLY while waiting (`0%` idle CPU)
"""

from __future__ import annotations

import ctypes
import logging
import os
import sys
import time
from typing import Any, Dict, List, Optional
import requests

from PyQt6.QtCore import QObject, QPoint, QRect, QTimer, pyqtSignal
from PyQt6.QtGui import QCursor, QGuiApplication

from ..generative_ui import normalize_walkthrough_call
from ..voice.sound_cues import play_ui_cue
from .desktop_canvas_overlay import DesktopCanvasOverlay, GuideCaptionPill
from .dpi_utils import API_BASE, get_screen_dpr, physical_rect_to_logical
from .overlay_manager import FloatingOverlayManager
from .pixel_theme import DEFAULT_PALETTE, temporary_capture_exclusion

logger = logging.getLogger("orchestra.ui.guide_runner")


def _fuzzy_score(needle: str, candidate: str) -> float:
    n = " ".join((needle or "").lower().split())
    c = " ".join((candidate or "").lower().split())
    if not n or not c:
        return 0.0
    if n == c:
        return 1.0
    if n in c:
        return 0.88 - min(0.25, (len(c) - len(n)) * 0.005)
    n_tokens = set(n.split())
    c_tokens = set(c.split())
    if not n_tokens:
        return 0.0
    overlap = len(n_tokens & c_tokens) / float(len(n_tokens))
    return overlap * 0.72


def get_foreground_window_title() -> str:
    if sys.platform != "win32":
        return ""
    try:
        u32 = ctypes.windll.user32
        hwnd = u32.GetForegroundWindow()
        if not hwnd:
            return ""
        length = int(u32.GetWindowTextLengthW(hwnd) or 0)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        u32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value.strip()
    except Exception:
        return ""


class GuideRunner(QObject):
    """State machine synchronizing `guide_checklist`, `DesktopCanvasOverlay`, and `GuideCaptionPill`."""

    walkthrough_started = pyqtSignal(dict)
    beat_changed = pyqtSignal(int, int)
    walkthrough_finished = pyqtSignal(bool)  # True=completed, False=aborted/stopped

    def __init__(
        self,
        canvas: DesktopCanvasOverlay,
        overlay_manager: FloatingOverlayManager,
        accent_hex: str = DEFAULT_PALETTE["accent"],
        caption_pill: Optional[GuideCaptionPill] = None,
        parent=None,
    ):
        super().__init__(parent)
        self._canvas = canvas
        self._overlay_manager = overlay_manager
        self._accent = accent_hex or DEFAULT_PALETTE["accent"]
        self._caption_pill = caption_pill

        self._walkthrough: Optional[Dict[str, Any]] = None
        self._beats: List[Dict[str, str]] = []
        self._step_statuses: List[str] = []
        self._step_reasons: List[str] = []
        self._checklist_id: str = ""
        self._step_idx: int = 0
        self._active: bool = False
        self._target_rect: Optional[QRect] = None
        self._retry_attempt: int = 0
        self._prev_lbutton_down: bool = False
        self._hover_enter_ts: float = 0.0
        self._unrelated_fg_ticks: int = 0

        # Resolve timers (active ONLY during step location)
        self._resolve_timer = QTimer(self)
        self._resolve_timer.setSingleShot(True)
        self._resolve_timer.timeout.connect(self._attempt_locate_step)

        # Wait monitor (60Hz mouse/Esc polling ONLY while waiting on a beat; 0% idle CPU)
        self._wait_timer = QTimer(self)
        self._wait_timer.setInterval(16)
        self._wait_timer.timeout.connect(self._poll_wait_condition)

        # Foreground window watcher (1.5s interval while walkthrough active)
        self._fg_timer = QTimer(self)
        self._fg_timer.setInterval(1500)
        self._fg_timer.timeout.connect(self._check_foreground_context)

        if self._caption_pill is not None:
            self._wire_caption_pill(self._caption_pill)

    def _wire_caption_pill(self, pill: GuideCaptionPill) -> None:
        pill.next_clicked.connect(self.advance_beat)
        pill.stop_clicked.connect(self.stop)

    def _ensure_caption_pill(self) -> GuideCaptionPill:
        if self._caption_pill is None:
            self._caption_pill = GuideCaptionPill(accent_hex=self._accent)
            self._wire_caption_pill(self._caption_pill)
        return self._caption_pill

    def set_accent(self, accent_hex: str) -> None:
        self._accent = accent_hex or DEFAULT_PALETTE["accent"]
        self._canvas.set_accent(self._accent)

    @property
    def is_active(self) -> bool:
        return self._active

    def start_walkthrough(self, raw_payload: Dict[str, Any]) -> bool:
        norm = normalize_walkthrough_call(raw_payload)
        if not norm or not norm.get("beats"):
            return False

        self.stop(emit_signal=False)
        self._walkthrough = norm
        self._beats = list(norm["beats"])
        self._step_statuses = ["todo"] * len(self._beats)
        self._step_reasons = [""] * len(self._beats)
        self._checklist_id = f"guide_{norm['id']}"
        self._step_idx = 0
        self._active = True
        self._unrelated_fg_ticks = 0

        self.walkthrough_started.emit(norm)
        self._begin_current_beat()
        return True

    def _sync_checklist_card(self):
        if not self._walkthrough:
            return
        steps_payload = []
        for idx, beat in enumerate(self._beats):
            entry: Dict[str, Any] = {
                "label": beat.get("say") or beat.get("label") or f"Step {idx + 1}",
                "status": self._step_statuses[idx],
            }
            if self._step_reasons[idx]:
                entry["reason"] = self._step_reasons[idx]
            steps_payload.append(entry)

        self._overlay_manager.spawn_widget({
            "id": self._checklist_id,
            "type": "guide_checklist",
            "title": self._walkthrough.get("title") or "Interactive Guide",
            "data": {
                "subtitle": self._walkthrough.get("app_hint") or "STEP-TRAIL GUIDE",
                "steps": steps_payload,
            },
        })

    def _begin_current_beat(self):
        if not self._active:
            return
        if self._step_idx >= len(self._beats):
            self._complete_walkthrough()
            return

        self._wait_timer.stop()
        self._resolve_timer.stop()
        self._target_rect = None
        self._retry_attempt = 0
        self._hover_enter_ts = 0.0
        self._prev_lbutton_down = False

        for i in range(len(self._beats)):
            if i < self._step_idx and self._step_statuses[i] != "bad":
                self._step_statuses[i] = "ok"
            elif i == self._step_idx:
                self._step_statuses[i] = "now"
                self._step_reasons[i] = ""
            elif self._step_statuses[i] == "now":
                self._step_statuses[i] = "todo"

        self._sync_checklist_card()
        beat = self._beats[self._step_idx]
        pill = self._ensure_caption_pill()
        pill.set_step(
            step_num=self._step_idx + 1,
            total_steps=len(self._beats),
            caption=beat.get("say", ""),
            wait_mode=beat.get("wait", "click"),
            accent_hex=self._accent,
        )
        pill.show()
        pill.raise_()

        play_ui_cue("step")
        self.beat_changed.emit(self._step_idx + 1, len(self._beats))

        target_hint = beat.get("target_hint", "")
        if not target_hint:
            self._canvas.set_walkthrough_target(
                None,
                step_num=self._step_idx + 1,
                label=beat.get("label", ""),
                mark_type=beat.get("mark_type", "ring"),
            )
            self._start_wait_monitoring()
            return

        # Offscreen/pytest resolves synchronously without waiting 350ms
        is_headless = (
            os.environ.get("QT_QPA_PLATFORM") == "offscreen"
            or bool(os.environ.get("PYTEST_CURRENT_TEST"))
        )
        if not is_headless:
            try:
                is_headless = QGuiApplication.platformName() == "offscreen"
            except Exception:
                pass
        if is_headless:
            self._attempt_locate_step()
        else:
            self._resolve_timer.start(350)
            if not self._fg_timer.isActive():
                self._fg_timer.start()

    def _match_uia_target(self, target_hint: str, app_hint: str = "") -> Optional[QRect]:
        """Search Windows UIA clickable elements for fuzzy target_hint match."""
        if not target_hint:
            return None
        try:
            from ..tools.uia_explorer import get_clickable_elements

            window_query = app_hint or get_foreground_window_title()
            if not window_query:
                return None
            elements = get_clickable_elements(window_query)
            best_score = 0.0
            best_rect: Optional[Dict[str, Any]] = None
            for el in elements or ():
                if not isinstance(el, dict):
                    continue
                score = _fuzzy_score(target_hint, str(el.get("name") or ""))
                if score > best_score and isinstance(el.get("rect"), dict):
                    best_score = score
                    best_rect = el["rect"]

            if best_rect and best_score >= 0.48:
                left = int(best_rect.get("left", 0))
                top = int(best_rect.get("top", 0))
                right = int(best_rect.get("right", left + 24))
                bottom = int(best_rect.get("bottom", top + 24))
                dpr = get_screen_dpr(QPoint(left, top))
                return physical_rect_to_logical(left, top, right, bottom, dpr)
        except Exception as exc:
            logger.debug(f"UIA locate attempt skipped: {exc}")
        return None

    def _fallback_vision_ocr_locate(self, target_hint: str, app_hint: str = "") -> Optional[QRect]:
        """Automatic fallback to `/api/vision/locate_target` (Vision crop / WinRT OCR)."""
        if not target_hint:
            return None
        try:
            payload: Dict[str, Any] = {"target_hint": target_hint, "app_hint": app_hint}
            if os.environ.get("QT_QPA_PLATFORM") != "offscreen" and not os.environ.get("PYTEST_CURRENT_TEST"):
                try:
                    import base64
                    import io
                    from PIL import ImageGrab

                    with temporary_capture_exclusion():
                        grab = ImageGrab.grab(all_screens=True)
                    buf = io.BytesIO()
                    grab.save(buf, format="PNG")
                    payload["image_base64"] = base64.b64encode(buf.getvalue()).decode("ascii")
                except Exception:
                    pass
            resp = requests.post(
                f"{API_BASE}/api/vision/locate_target",
                json=payload,
                timeout=12,
            )
            if resp.status_code == 200:
                data = resp.json()
                if data.get("found") and isinstance(data.get("rect"), (list, tuple)) and len(data["rect"]) == 4:
                    rx, ry, rw, rh = (int(v) for v in data["rect"])
                    if rw > 2 and rh > 2:
                        dpr = get_screen_dpr(QPoint(rx, ry))
                        return physical_rect_to_logical(rx, ry, rx + rw, ry + rh, dpr)
        except Exception as exc:
            logger.debug(f"Vision/OCR fallback locate skipped: {exc}")
        return None

    def _attempt_locate_step(self):
        if not self._active or self._step_idx >= len(self._beats) or not self._walkthrough:
            return
        beat = self._beats[self._step_idx]
        target_hint = beat.get("target_hint", "")
        app_hint = self._walkthrough.get("app_hint", "")

        rect = self._match_uia_target(target_hint, app_hint=app_hint)
        if rect is None:
            is_headless = bool(os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("QT_QPA_PLATFORM") == "offscreen")
            if not is_headless and self._retry_attempt < 3:
                self._retry_attempt += 1
                self._resolve_timer.start(400)
                return
            rect = self._fallback_vision_ocr_locate(target_hint, app_hint=app_hint)

        self._target_rect = rect
        if rect is None and target_hint:
            self._step_reasons[self._step_idx] = "Target not visible — click Next when ready"
            self._step_statuses[self._step_idx] = "bad"
            self._sync_checklist_card()
            play_ui_cue("error")

        self._canvas.set_walkthrough_target(
            rect,
            step_num=self._step_idx + 1,
            label=beat.get("label", ""),
            mark_type=beat.get("mark_type", "ring"),
        )
        self._start_wait_monitoring()

    def _start_wait_monitoring(self):
        is_headless = bool(os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("QT_QPA_PLATFORM") == "offscreen")
        if not is_headless and self._active and not self._wait_timer.isActive():
            self._wait_timer.start()

    def _poll_wait_condition(self):
        if not self._active or self._step_idx >= len(self._beats):
            self._wait_timer.stop()
            return

        # Esc immediately cancels walkthrough cleanly
        if sys.platform == "win32":
            try:
                u32 = ctypes.windll.user32
                if u32.GetAsyncKeyState(0x1B) & 0x8000:
                    self.stop()
                    return
            except Exception:
                pass

        beat = self._beats[self._step_idx]
        wait_mode = beat.get("wait", "click")
        if wait_mode == "none" or self._target_rect is None:
            return

        hit_rect = self._target_rect.adjusted(-10, -10, 10, 10)
        cur_pt = QCursor.pos()
        inside = hit_rect.contains(cur_pt)

        if wait_mode == "hover":
            now = time.monotonic()
            if inside:
                if self._hover_enter_ts <= 0.0:
                    self._hover_enter_ts = now
                elif (now - self._hover_enter_ts) >= 0.5:
                    self.advance_beat()
            else:
                self._hover_enter_ts = 0.0
            return

        # wait_mode == "click": advance on rising mouse press inside target box
        if sys.platform == "win32":
            try:
                l_down = bool(ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000)
                if l_down and not self._prev_lbutton_down and inside:
                    self._prev_lbutton_down = True
                    QTimer.singleShot(200, self.advance_beat)
                    return
                self._prev_lbutton_down = l_down
            except Exception:
                pass

    def _check_foreground_context(self):
        if not self._active or not self._walkthrough:
            self._fg_timer.stop()
            return
        app_hint = (self._walkthrough.get("app_hint") or "").strip().lower()
        if not app_hint:
            return
        title = get_foreground_window_title().lower()
        if not title or app_hint in title or "darki" in title or "orchestra" in title:
            self._unrelated_fg_ticks = 0
        else:
            self._unrelated_fg_ticks += 1
            if self._unrelated_fg_ticks >= 3:
                logger.info(f"Walkthrough auto-stopped after foreground shift away from '{app_hint}' -> '{title}'")
                self.stop()

    def advance_beat(self):
        if not self._active:
            return
        if self._step_idx < len(self._beats):
            if self._step_statuses[self._step_idx] != "bad":
                self._step_statuses[self._step_idx] = "ok"
            self._step_idx += 1
        self._begin_current_beat()

    def _complete_walkthrough(self):
        self._active = False
        self._wait_timer.stop()
        self._resolve_timer.stop()
        self._fg_timer.stop()

        for i in range(len(self._step_statuses)):
            if self._step_statuses[i] != "bad":
                self._step_statuses[i] = "ok"
        self._sync_checklist_card()

        self._canvas.clear_walkthrough()
        if self._caption_pill is not None:
            self._caption_pill.hide()
        play_ui_cue("done")
        self.walkthrough_finished.emit(True)

    def stop(self, emit_signal: bool = True):
        was_active = self._active
        self._active = False
        self._wait_timer.stop()
        self._resolve_timer.stop()
        self._fg_timer.stop()
        self._canvas.clear_walkthrough()
        if self._caption_pill is not None:
            self._caption_pill.hide()
        if emit_signal and was_active:
            play_ui_cue("close")
            self.walkthrough_finished.emit(False)
