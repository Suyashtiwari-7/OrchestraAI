"""
OrchestraAI — Ultra-Smooth Top-Screen HUD Timer (Dynamic Island Glassmorphic Style)
===================================================================================
A sleek, modern, ultra-high-definition floating capsule pinned to the top of the screen.
Features:
  - 8K-smooth antialiased rounded pill geometry with specular frosted glass borders
  - Live animated circular progress ring (electric cyan / emerald)
  - Tabular zero-jitter countdown typography
  - Micro-interactions: hover expansion, drag & snap-to-top, pause/resume, dismiss
  - Completion alert: pulsing beacon, audio chime, and spoken TTS alert
"""

import math
import time
from typing import Optional, Dict, Any

from PyQt6.QtWidgets import (
    QWidget, QHBoxLayout, QLabel, QPushButton, QGraphicsDropShadowEffect,
    QApplication,
)
from PyQt6.QtCore import (
    Qt, QTimer, QPoint, QRectF, QPropertyAnimation, QEasingCurve,
    pyqtSignal, pyqtProperty,
)
from PyQt6.QtGui import (
    QPainter, QColor, QFont, QPen, QBrush, QLinearGradient,
    QPainterPath, QCursor, QFontDatabase,
)


class TopTimerHUD(QWidget):
    """Ultra-modern floating Dynamic Island timer pill pinned to the top of the display."""

    timer_finished = pyqtSignal(str)
    timer_cancelled = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)

        # State
        self.timer_id: str = ""
        self.title: str = "TIMER"
        self.total_seconds: float = 60.0
        self.remaining_seconds: float = 60.0
        self.target_timestamp: float = 0.0
        self.is_paused: bool = False
        self.is_finished: bool = False
        self._hovered: bool = False

        # Visual dimensions & animation
        self._width: int = 280
        self._height: int = 44
        self._ring_pulse: float = 0.0

        # Dragging state
        self._dragging: bool = False
        self._drag_start_pos: QPoint = QPoint()

        # Modern drop shadow
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(28)
        shadow.setOffset(0, 8)
        shadow.setColor(QColor(0, 0, 0, 170))
        self.setGraphicsEffect(shadow)

        # 1-second update timer + 30fps animation timer for pulse/ring
        self._tick_timer = QTimer(self)
        self._tick_timer.timeout.connect(self._on_tick)

        self._anim_timer = QTimer(self)
        self._anim_timer.timeout.connect(self._on_anim_frame)

        self._auto_dismiss_timer = QTimer(self)
        self._auto_dismiss_timer.setSingleShot(True)
        self._auto_dismiss_timer.timeout.connect(self.dismiss)

        self.setFixedSize(self._width, self._height)
        self._reposition_top_center()

    def _reposition_top_center(self):
        screen = QApplication.primaryScreen()
        if not screen:
            return
        geo = screen.availableGeometry()
        x = geo.x() + (geo.width() - self._width) // 2
        y = geo.y() + 16
        self.move(x, y)

    def start_timer(self, title: str, duration_seconds: float, target_timestamp: Optional[float] = None):
        """Starts a countdown timer and reveals the sleek top capsule."""
        self.title = (title or "TIMER").strip()
        self.total_seconds = max(1.0, float(duration_seconds))
        now = time.time()
        if target_timestamp and target_timestamp > now:
            self.target_timestamp = float(target_timestamp)
            self.remaining_seconds = max(0.0, self.target_timestamp - now)
            self.total_seconds = max(self.total_seconds, self.remaining_seconds)
        else:
            self.remaining_seconds = self.total_seconds
            self.target_timestamp = now + self.total_seconds

        self.is_paused = False
        self.is_finished = False
        self._ring_pulse = 0.0

        self.show()
        self.raise_()
        self._reposition_top_center()

        self._tick_timer.stop()
        self._tick_timer.start(1000)

        self._anim_timer.stop()
        self._anim_timer.start(33)  # ~30 fps smooth ring pulse

        self.update()

    def _on_tick(self):
        if self.is_paused or self.is_finished:
            return

        now = time.time()
        self.remaining_seconds = max(0.0, self.target_timestamp - now)
        if self.remaining_seconds <= 0.0:
            self._handle_completed()
        self.update()

    def _on_anim_frame(self):
        if self.is_finished:
            self._ring_pulse = (self._ring_pulse + 0.12) % (2 * math.pi)
            self.update()

    def _handle_completed(self):
        self.is_finished = True
        self.remaining_seconds = 0.0
        self._tick_timer.stop()

        # Play sound cue safely
        try:
            from ..voice.sound_cues import play_ui_cue
            play_ui_cue("done")
        except Exception:
            pass

        # Speak completion through TTS
        try:
            from ..darki_main import tts_engine
            if tts_engine:
                tts_engine.speak_text_async(f"Time's up! Your reminder for {self.title} is ready.")
        except Exception:
            pass

        self.timer_finished.emit(self.title)
        self._auto_dismiss_timer.start(45000)  # Auto-dismiss after 45 seconds if untouched
        self.update()

    def pause_toggle(self):
        if self.is_finished:
            self.dismiss()
            return
        self.is_paused = not self.is_paused
        if not self.is_paused:
            # Recompute target timestamp
            self.target_timestamp = time.time() + self.remaining_seconds
        self.update()

    def dismiss(self):
        self._tick_timer.stop()
        self._anim_timer.stop()
        self._auto_dismiss_timer.stop()
        self.hide()
        self.timer_cancelled.emit(self.title)

    # --- Mouse & Interaction Events ---
    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            # Check if clicked close 'X' button on right edge
            close_rect = QRectF(self.width() - 36, (self.height() - 24) / 2, 24, 24)
            if close_rect.contains(event.position()):
                self.dismiss()
                return

            # Check if clicked play/pause on ring
            ring_rect = QRectF(10, (self.height() - 26) / 2, 26, 26)
            if ring_rect.contains(event.position()):
                self.pause_toggle()
                return

            self._dragging = True
            self._drag_start_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event):
        if self._dragging and event.buttons() & Qt.MouseButton.LeftButton:
            new_pos = event.globalPosition().toPoint() - self._drag_start_pos
            self.move(new_pos)
            event.accept()

    def mouseReleaseEvent(self, event):
        self._dragging = False
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            # Double click snaps cleanly back to top center!
            self._reposition_top_center()
            event.accept()

    # --- 8K Smooth Glassmorphism Rendering ---
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        w = float(self.width())
        h = float(self.height())
        radius = h / 2.0

        pill_rect = QRectF(1.0, 1.0, w - 2.0, h - 2.0)
        path = QPainterPath()
        path.addRoundedRect(pill_rect, radius, radius)

        # 1. Ultra-deep obsidian glass gradient
        bg_grad = QLinearGradient(0, 0, 0, h)
        if self.is_finished:
            # Pulsing emerald/gold beacon on finish
            pulse_alpha = int(220 + 35 * math.sin(self._ring_pulse))
            bg_grad.setColorAt(0.0, QColor(20, 36, 32, pulse_alpha))
            bg_grad.setColorAt(1.0, QColor(10, 20, 18, 245))
        elif self.is_paused:
            bg_grad.setColorAt(0.0, QColor(26, 24, 18, 235))
            bg_grad.setColorAt(1.0, QColor(16, 14, 10, 245))
        else:
            bg_grad.setColorAt(0.0, QColor(12, 17, 28, 235))
            bg_grad.setColorAt(1.0, QColor(7, 10, 18, 245))

        painter.fillPath(path, QBrush(bg_grad))

        # 2. Specular frosted glass border (1px continuous gradient highlight)
        border_pen = QPen()
        border_pen.setWidthF(1.2)
        border_grad = QLinearGradient(0, 0, 0, h)
        if self.is_finished:
            border_grad.setColorAt(0.0, QColor(16, 185, 129, 220))
            border_grad.setColorAt(1.0, QColor(5, 150, 105, 90))
        elif self.is_paused:
            border_grad.setColorAt(0.0, QColor(245, 158, 11, 200))
            border_grad.setColorAt(1.0, QColor(180, 83, 9, 70))
        else:
            border_grad.setColorAt(0.0, QColor(255, 255, 255, 55))
            border_grad.setColorAt(0.5, QColor(0, 242, 254, 80))
            border_grad.setColorAt(1.0, QColor(255, 255, 255, 16))

        border_pen.setBrush(border_grad)
        painter.setPen(border_pen)
        painter.drawPath(path)

        # 3. Left Circular Progress Ring
        ring_size = 24.0
        ring_x = 12.0
        ring_y = (h - ring_size) / 2.0
        ring_rect = QRectF(ring_x, ring_y, ring_size, ring_size)

        # Ring background track
        track_pen = QPen(QColor(255, 255, 255, 22), 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(track_pen)
        painter.drawEllipse(ring_rect)

        # Active progress arc
        fraction = 0.0
        if self.total_seconds > 0:
            fraction = max(0.0, min(1.0, self.remaining_seconds / self.total_seconds))

        span_angle = int(-fraction * 360 * 16)
        start_angle = 90 * 16

        arc_pen = QPen()
        arc_pen.setWidthF(2.6)
        arc_pen.setCapStyle(Qt.PenCapStyle.RoundCap)

        if self.is_finished:
            arc_pen.setColor(QColor(16, 185, 129))
        elif self.is_paused:
            arc_pen.setColor(QColor(245, 158, 11))
        else:
            # Electric cyan-teal progress gradient
            arc_pen.setColor(QColor(0, 242, 254))

        painter.setPen(arc_pen)
        painter.drawArc(ring_rect, start_angle, span_angle)

        # Center dot/icon inside ring
        center_x = ring_rect.center().x()
        center_y = ring_rect.center().y()
        painter.setPen(Qt.PenStyle.NoPen)
        if self.is_finished:
            painter.setBrush(QColor(16, 185, 129))
            painter.drawEllipse(QPoint(int(center_x), int(center_y)), 3, 3)
        elif self.is_paused:
            painter.setBrush(QColor(245, 158, 11))
            painter.drawRect(int(center_x - 3), int(center_y - 3), 2, 6)
            painter.drawRect(int(center_x + 1), int(center_y - 3), 2, 6)
        else:
            painter.setBrush(QColor(0, 242, 254, 180))
            painter.drawEllipse(QPoint(int(center_x), int(center_y)), 2, 2)

        # 4. Tabular Countdown Typography & Task Label
        text_x = ring_x + ring_size + 10.0
        rem_int = int(math.ceil(self.remaining_seconds))
        hours = rem_int // 3600
        mins = (rem_int % 3600) // 60
        secs = rem_int % 60

        if hours > 0:
            time_str = f"{hours:02d}:{mins:02d}:{secs:02d}"
        else:
            time_str = f"{mins:02d}:{secs:02d}"

        if self.is_finished:
            time_str = "00:00"

        # Time Text
        time_font = QFont("Segoe UI Variable Text", 12, QFont.Weight.DemiBold)
        time_font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
        painter.setFont(time_font)

        if self.is_finished:
            painter.setPen(QColor(16, 185, 129))
        elif self.is_paused:
            painter.setPen(QColor(245, 158, 11))
        else:
            painter.setPen(QColor(248, 250, 252))

        time_rect = QRectF(text_x, 0, 76, h)
        painter.drawText(time_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, time_str)

        # Separator bullet
        sep_x = text_x + 72
        painter.setPen(QColor(255, 255, 255, 45))
        painter.drawText(QRectF(sep_x, 0, 10, h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignHCenter, "·")

        # Task Name (truncated cleanly)
        label_font = QFont("Segoe UI Variable Text", 9, QFont.Weight.Medium)
        label_font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
        painter.setFont(label_font)

        task_display = self.title.upper()
        if self.is_finished:
            task_display = "TIME'S UP!"
        elif self.is_paused:
            task_display = f"{task_display} (PAUSED)"

        label_x = sep_x + 10
        avail_label_w = max(40.0, w - label_x - 38.0)
        label_rect = QRectF(label_x, 0, avail_label_w, h)

        if self.is_finished:
            painter.setPen(QColor(16, 185, 129, 230))
        elif self.is_paused:
            painter.setPen(QColor(245, 158, 11, 220))
        else:
            painter.setPen(QColor(148, 163, 184))

        metrics = painter.fontMetrics()
        elided = metrics.elidedText(task_display, Qt.TextElideMode.ElideRight, int(avail_label_w))
        painter.drawText(label_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)

        # 5. Right Close '✕' Button
        close_x = w - 30.0
        close_y = (h - 18.0) / 2.0
        close_rect = QRectF(close_x, close_y, 18.0, 18.0)

        if self._hovered:
            painter.setBrush(QColor(255, 255, 255, 20))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(close_rect)

        close_font = QFont("Segoe UI Variable Text", 9, QFont.Weight.Bold)
        painter.setFont(close_font)
        painter.setPen(QColor(255, 255, 255, 140) if self._hovered else QColor(255, 255, 255, 75))
        painter.drawText(close_rect, Qt.AlignmentFlag.AlignCenter, "✕")

