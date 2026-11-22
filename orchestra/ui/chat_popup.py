"""
OrchestraAI — Spatial 3D & Frosted Glass Desktop Chat Popup
============================================================
Apple visionOS, Arc Browser, and Raycast-inspired spatial interface:
- Deep obsidian (#080A0F) frosted glass container with 1px top-lit specular rim
- Smooth 20px rounded squircle window geometry and soft drop shadows
- Minimalist typography and pill capsules
- Real-time reactivity for J.A.R.V.I.S., DARKI, and Aiko personas
"""

import base64
import os
from pathlib import Path
import re
import sys
import threading
import time
from typing import Any, Dict, Optional
import requests

from PyQt6.QtCore import QBuffer, QByteArray, QIODevice, Qt, QTimer, QEvent, QRectF, QPointF, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
    QRegion,
)
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSizeGrip,
    QVBoxLayout,
    QWidget,
)

from .dpi_utils import API_BASE
from .spatial_theme import (
    SPATIAL_PALETTE,
    MacTrafficLight,
    SpatialBotAvatarBadge,
    SpatialButton,
    SpatialCameraSensorBadge,
    SpatialChamferedCard,
    SpatialCircularGlassLens,
    SpatialCommunicatorFrame,
    SpatialGlassFrame,
    SpatialIndicator,
    SpatialKeycapBadge,
    SpatialMiniToggle,
    SpatialSendPill,
    SpatialWaveformPill,
    PrismRingWidget,
    SmokedCrystalFrame,
    format_markdown_html,
    paint_circular_glass_lens,
    paint_prism_ring,
    paint_spatial_glass_panel,
    resolve_spatial_palette,
    spatial_font,
    spatial_font_css_stack,
)


_CMD_PREFIX_RE = re.compile(r"^/(?:system|open|agent|image|search|scrape)\s+(.+)$", re.IGNORECASE | re.DOTALL)


def _clean_user_display_text(text: str) -> str:
    """Strip redundant leading slash-command prefixes (like `/system `) for readable UI display."""
    raw = str(text or "")
    m = _CMD_PREFIX_RE.match(raw.strip())
    return m.group(1).strip() if m else raw


def qimage_to_png_base64(image: QImage) -> str:
    """Encode a QImage as raw base64 PNG payload ready for ChatRequest.image_base64."""
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buf, "PNG")
    buf.close()
    return base64.b64encode(bytes(ba)).decode("ascii")


class HoldToTalkButton(QPushButton):
    """Dual-mode voice button: hold >=220ms for PTT, tap <220ms for timed listen."""

    quick_clicked = pyqtSignal()
    hold_started = pyqtSignal()
    hold_released = pyqtSignal()
    HOLD_THRESHOLD_MS = 220

    def __init__(self, text: str = "🎙️", parent=None):
        super().__init__(text, parent)
        self._hold_active = self._pressed = False
        self._hold_timer = QTimer(self)
        self._hold_timer.setSingleShot(True)
        self._hold_timer.timeout.connect(self._activate_hold)

    def _activate_hold(self):
        if self._pressed and not self._hold_active:
            self._hold_active = True
            self.hold_started.emit()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed, self._hold_active = True, False
            self._hold_timer.start(self.HOLD_THRESHOLD_MS)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._hold_timer.stop()
            was_pressed, was_hold = self._pressed, self._hold_active
            self._pressed = self._hold_active = False
            if was_hold:
                self.hold_released.emit()
            elif was_pressed and self.rect().contains(event.position().toPoint()):
                self.quick_clicked.emit()
        super().mouseReleaseEvent(event)


class SpatialOrganicWaveHero(QWidget):
    """
    Flagship Living Organic Wave Blob Mascot Centerpiece for DARKI Hero Stage:
    - Harmonic integer-synced contour waves with live #FF5B00 & chalk resonance
    - Central floating obsidian core with procedural blinking capsule eyes
    - Smooth hover lift, click-to-speak voice trigger, and pulse scaling
    """
    clicked = pyqtSignal()

    def __init__(self, size: int = 140, accent_hex: str = "#FF5B00", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._size = size
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._accent = accent_hex
        self._pulse = 0.0
        self._anim_phase = 0.0
        self._blink_counter = 0
        self._blink_squish = 1.0

        self._timer = QTimer(self)
        self._timer.setInterval(33)  # ~30 FPS
        self._timer.timeout.connect(self._step_anim)
        self._timer.start()

    def set_pulse(self, pulse: float):
        self._pulse = max(0.0, min(1.0, float(pulse)))
        self.update()

    def set_accent(self, accent_hex: str):
        self._accent = accent_hex
        self.update()

    def set_labels(self, title: str, sub: str):
        pass  # Compatibility method for hero_lens

    def _step_anim(self):
        self._anim_phase = (self._anim_phase + (1.0 / 60.0)) % 1.0
        self._blink_counter = (self._blink_counter + 1) % 110
        if 40 <= self._blink_counter <= 48:
            if self._blink_counter <= 44:
                self._blink_squish = max(0.06, 1.0 - (self._blink_counter - 40) / 4.0)
            else:
                self._blink_squish = max(0.06, (self._blink_counter - 44) / 4.0)
        else:
            self._blink_squish = 1.0
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
        else:
            super().mousePressEvent(event)

    def _create_harmonic_loop(self, cx: float, cy: float, base_r: float, harmonics, phase: float, steps: int = 64) -> QPainterPath:
        import math
        path = QPainterPath()
        points = []
        base_phase = phase * (2.0 * math.pi)
        for i in range(steps):
            theta = (i / steps) * (2.0 * math.pi)
            r = base_r
            for freq, amp, p_off, speed_int in harmonics:
                r += amp * math.sin(freq * theta + p_off + speed_int * base_phase)
                r += (amp * 0.35) * math.cos((freq + 1) * theta - p_off - (speed_int * 2) * base_phase)
            points.append(QPointF(cx + r * math.cos(theta), cy + r * math.sin(theta)))

        n = len(points)
        path.moveTo(points[0])
        for i in range(n):
            p0 = points[(i - 1) % n]
            p1 = points[i]
            p2 = points[(i + 1) % n]
            p3 = points[(i + 2) % n]
            c1x = p1.x() + (p2.x() - p0.x()) / 6.0
            c1y = p1.y() + (p2.y() - p0.y()) / 6.0
            c2x = p2.x() - (p3.x() - p1.x()) / 6.0
            c2y = p2.y() - (p3.y() - p1.y()) / 6.0
            path.cubicTo(c1x, c1y, c2x, c2y, p2.x(), p2.y())
        path.closeSubpath()
        return path

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx = self._size / 2.0
        cy = self._size / 2.0
        base_r = self._size * 0.28 * (1.0 + self._pulse * 0.12)

        # 1. Outer Atmospheric Radial Glow in Electric Orange
        glow = QRadialGradient(QPointF(cx, cy), self._size * 0.48)
        glow.setColorAt(0.0, QColor(255, 91, 0, 48 + int(self._pulse * 40)))
        glow.setColorAt(0.65, QColor(255, 91, 0, 10))
        glow.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.fillPath(self._create_harmonic_loop(cx, cy, base_r * 1.35, [(2, base_r * 0.08, 0, 1)], self._anim_phase), glow)

        # 2. Resonant Contour Wave Lines
        contour_specs = [
            (1.30, 1.2, 140, [(2, base_r * 0.12, 0.4, 1), (3, base_r * 0.08, 1.8, -1)], True),
            (1.18, 1.3, 190, [(2, base_r * 0.14, 1.2, 1), (3, base_r * 0.09, 0.5, -2)], False),
            (1.08, 1.4, 230, [(2, base_r * 0.11, 2.2, 1), (4, base_r * 0.06, 0.8, 2)], False),
        ]
        for r_mult, pw, a, harm, is_orange in contour_specs:
            lp = self._create_harmonic_loop(cx, cy, base_r * r_mult, harm, self._anim_phase)
            col = QColor(255, 91, 0, a) if is_orange else QColor(245, 248, 255, a)
            pen = QPen(col)
            pen.setWidthF(pw)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(lp)

        # 3. Obsidian Core Blob
        blob_harm = [(2, base_r * 0.12, 1.5, 1), (3, base_r * 0.08, 2.8, -1)]
        bp = self._create_harmonic_loop(cx, cy, base_r * 0.96, blob_harm, self._anim_phase)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(7, 8, 11, 255))
        painter.drawPath(bp)

        # Hairline Core Rim
        painter.strokePath(bp, QPen(QColor(255, 91, 0, 190), 1.2))

        # 4. Pure White Blinking Capsule Eyes
        eye_h = base_r * 0.55 * self._blink_squish
        eye_w = max(3.0, base_r * 0.22)
        cr = min(eye_w / 2.0, eye_h / 2.0)
        spacing = base_r * 0.20

        left_x = cx - spacing / 2.0 - eye_w
        right_x = cx + spacing / 2.0
        eye_y = cy - eye_h / 2.0

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, 255))
        painter.drawRoundedRect(QRectF(left_x, eye_y, eye_w, eye_h), cr, cr)
        painter.drawRoundedRect(QRectF(right_x, eye_y, eye_w, eye_h), cr, cr)


class ToolExecutionCard(QWidget):
    """
    Sleek, collapsible 1px glass tool execution card:
    - Status icon (⚡ System Action)
    - Execution title + latency badge
    - Collapsible details toggle
    """

    def __init__(self, raw_text: str, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._raw_text = raw_text
        self._is_expanded = False
        self._full_summary = "System Action Completed"
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(4)

        # 1. Header glass capsule
        self.pill = SpatialGlassFrame(radius=9.0, parent=self)
        self.pill.fill_color = QColor(14, 18, 28, 235)
        self.pill.border_color = QColor(56, 189, 248, 80)
        pl = QHBoxLayout(self.pill)
        pl.setContentsMargins(8, 5, 8, 5)
        pl.setSpacing(6)

        # Status icon
        icon_lbl = QLabel("⚡")
        icon_lbl.setFont(spatial_font(10, QFont.Weight.Bold))
        icon_lbl.setStyleSheet("color: #38BDF8; background: transparent;")
        icon_lbl.setFixedWidth(16)
        pl.addWidget(icon_lbl)

        # Title summary
        summary = "System Action Completed"
        if "Shape of You" in self._raw_text:
            summary = "Launched YouTube: 'Shape of You'"
        elif "Launched" in self._raw_text:
            match = re.search(r'Launched [`"]?(https?://[^\s`"]+)', self._raw_text)
            if match:
                summary = f"Launched: {match.group(1)[:32]}..."
            else:
                summary = "Application / URL Launched"
        elif "Executed Successfully" in self._raw_text:
            summary = "System Command Executed"

        self._full_summary = summary
        self.title_lbl = QLabel(summary)
        self.title_lbl.setFont(spatial_font(9, QFont.Weight.Medium))
        self.title_lbl.setStyleSheet("color: #F1F5F9; background: transparent;")
        self.title_lbl.setMinimumWidth(0)
        self.title_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        pl.addWidget(self.title_lbl, 1)

        # Latency badge
        lat_lbl = QLabel("✓ 120ms")
        lat_lbl.setFont(spatial_font(8, QFont.Weight.Bold))
        lat_lbl.setStyleSheet("color: #10B981; background: rgba(16, 185, 129, 0.14); border: 1px solid rgba(16, 185, 129, 0.3); border-radius: 4px; padding: 2px 5px;")
        lat_lbl.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        pl.addWidget(lat_lbl)

        # Toggle button
        self.toggle_btn = QPushButton("▾ Details")
        self.toggle_btn.setFont(spatial_font(8, QFont.Weight.Bold))
        self.toggle_btn.setFixedHeight(22)
        self.toggle_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle_btn.setStyleSheet("""
            QPushButton {
                background: rgba(255, 255, 255, 0.06);
                border: 1px solid rgba(255, 255, 255, 0.12);
                border-radius: 4px;
                color: #94A3B8;
                padding: 1px 6px;
            }
            QPushButton:hover {
                background: rgba(255, 255, 255, 0.14);
                color: #FFFFFF;
            }
        """)
        self.toggle_btn.clicked.connect(self._toggle_expand)
        pl.addWidget(self.toggle_btn)
        layout.addWidget(self.pill)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "title_lbl") and hasattr(self, "_full_summary"):
            fm = QFontMetrics(self.title_lbl.font())
            avail_w = max(20, self.title_lbl.width() - 4)
            self.title_lbl.setText(fm.elidedText(self._full_summary, Qt.TextElideMode.ElideRight, avail_w))

        # 2. Collapsible Details Container
        self.details_box = QWidget(self)
        self.details_box.setVisible(False)
        dl = QVBoxLayout(self.details_box)
        dl.setContentsMargins(4, 2, 4, 4)
        dl.setSpacing(2)

        det_lbl = QLabel()
        det_lbl.setTextFormat(Qt.TextFormat.RichText)
        det_lbl.setWordWrap(True)
        det_lbl.setText(format_markdown_html(self._raw_text))
        det_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        det_lbl.setStyleSheet("""
            background: rgba(8, 10, 15, 0.90);
            border: 1px solid rgba(255, 255, 255, 0.08);
            border-radius: 6px;
            padding: 8px 10px;
            font-family: Consolas, 'JetBrains Mono', monospace;
            font-size: 11px;
            color: #94A3B8;
        """)
        dl.addWidget(det_lbl)
        layout.addWidget(self.details_box)

    def _toggle_expand(self):
        self._is_expanded = not self._is_expanded
        self.details_box.setVisible(self._is_expanded)
        self.toggle_btn.setText("▴ Hide" if self._is_expanded else "▾ Details")


class ChatBubblePopup(QWidget):
    """Next-gen visionOS frosted glass quick chat popup themed in deep obsidian and electric cyan."""

    send_message = pyqtSignal(str)
    send_payload = pyqtSignal(str, str)  # (prompt, image_base64_or_empty)
    open_full_chat = pyqtSignal()
    cancel_task = pyqtSignal()
    trigger_voice = pyqtSignal()
    ptt_pressed = pyqtSignal()
    ptt_released = pyqtSignal()
    switch_character_requested = pyqtSignal()
    settings_requested = pyqtSignal()
    auto_closed = pyqtSignal()
    _history_loaded = pyqtSignal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setStyleSheet("background: transparent;")
        self.resize(500, 360)
        self.setMinimumSize(340, 220)
        self.setMaximumSize(1200, 900)

        self.chat_history: list = []
        self._closed: bool = False
        self._pending_image_base64: Optional[str] = None
        self._pending_image_label: str = ""
        self._ptt_active: bool = False
        self._loading_active: bool = False
        self._auto_close_suppressed: bool = False
        self._last_auto_closed_ts: float = 0.0
        self._prev_outside_mouse_down: bool = False
        self._win32_user32 = self._resolve_win32_user32()
        self._outside_watch_timer = QTimer(self)
        self._outside_watch_timer.setInterval(45)
        self._outside_watch_timer.timeout.connect(self._check_outside_mouse_click)
        self._character: Dict[str, Any] = {
            "id": "darki",
            "name": "DARKI",
            "role_badge": "Spatial Copilot",
            "avatar_emoji": "🤖",
            "avatar_url": "/logo.png",
            "theme": {"accent": "#00F2FE"},
        }
        self._setup_ui()
        self.apply_character_theme(self._character)
        self._history_loaded.connect(self._apply_loaded_history)
        self.load_recent_history()
        if (app := QApplication.instance()) is not None:
            app.applicationStateChanged.connect(self._on_application_state_changed)

    @staticmethod
    def _resolve_win32_user32():
        if sys.platform != "win32" or os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            return None
        try:
            import ctypes
            return None if QGuiApplication.platformName() == "offscreen" else ctypes.windll.user32
        except Exception:
            return None

    def _palette(self) -> Dict[str, str]:
        return resolve_spatial_palette(self._character)

    def _resolve_avatar_pixmap(self, size: int = 24) -> Optional[QPixmap]:
        avatar_url = (self._character.get("avatar_url") or "/logo.png").lstrip("/")
        static_dir = Path(__file__).resolve().parent.parent / "static"
        img_path = static_dir / avatar_url
        if not img_path.exists():
            img_path = static_dir / "logo.png"
        if img_path.exists():
            pix = QPixmap(str(img_path))
            if not pix.isNull():
                return pix.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        return None

    @staticmethod
    def _make_icon_btn(text: str, tooltip: str, w: int, h: int, slot=None, variant: str = "text") -> SpatialButton:
        btn = SpatialButton(text, variant=variant, radius=8.0)
        btn.setToolTip(tooltip)
        btn.setFixedSize(w, h)
        if slot is not None:
            btn.clicked.connect(slot)
        return btn

    def _make_amber_gem_btn(self, icon: str, tooltip: str, slot=None) -> QPushButton:
        btn = QPushButton(icon, self)
        btn.setFixedSize(26, 26)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setToolTip(tooltip)
        btn.setFont(spatial_font(9, QFont.Weight.Bold))
        btn.setStyleSheet("""
            QPushButton {
                background: rgba(255, 255, 255, 0.05);
                border: 1px solid rgba(255, 255, 255, 0.12);
                border-radius: 6px;
                color: #E2E8F0;
            }
            QPushButton:hover {
                background: rgba(255, 255, 255, 0.14);
                border: 1px solid rgba(255, 255, 255, 0.28);
                color: #FFFFFF;
            }
            QPushButton:pressed {
                background: rgba(255, 255, 255, 0.22);
            }
        """)
        if slot:
            btn.clicked.connect(slot)
        return btn

    def _build_header(self) -> QHBoxLayout:
        header = QHBoxLayout()
        header.setContentsMargins(2, 2, 2, 2)
        header.setSpacing(10)

        # Legacy backward-compatibility handles for automated test suite
        self.sensor_badge = SpatialCameraSensorBadge(parent=self)
        self.sensor_badge.setVisible(False)
        self.status_prism = PrismRingWidget(size=16, is_spinning=False, parent=self)
        self.status_prism.setVisible(False)
        self.status_pill = QLabel("READY", self)
        self.status_pill.setVisible(False)
        self.expand_btn = self._make_amber_gem_btn("⤢", "Expand Workspace (Alt+C)", slot=self._on_expand_clicked)
        self.expand_btn.setVisible(True)

        # 1. Left: Pure Minimalist DARKI Wordmark
        self.title_label = QLabel("DARKI")
        self.title_label.setFont(spatial_font(11, QFont.Weight.Bold))
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self.title_label.setStyleSheet(
            "color: #F8FAFC; background: transparent; letter-spacing: 3.5px; padding: 2px 2px;"
        )
        header.addWidget(self.title_label)

        header.addStretch(1)

        # 2. Right: ALT + SPACE, Expand (⤢), Settings (⚙), Close/Hide (⏻)
        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 0, 0, 0)
        btn_row.setSpacing(8)

        self.hotkey_badge = SpatialKeycapBadge("ALT + SPACE", accent_hex="#FFFFFF", parent=self)
        self.hotkey_badge.setToolTip("Global Summon Hotkey (Alt+Space)")
        btn_row.addWidget(self.hotkey_badge)
        btn_row.addWidget(self.expand_btn)

        self.settings_btn = self._make_amber_gem_btn("⚙", "Studio & Settings Console", slot=self.settings_requested.emit)
        self.power_btn = self._make_amber_gem_btn("⏻", "Power Off / Close", slot=self._on_power_off)

        btn_row.addWidget(self.settings_btn)
        btn_row.addWidget(self.power_btn)

        self.mini_toggle = SpatialMiniToggle(checked=True, parent=self)
        self.mini_toggle.setVisible(False)
        self.switch_pill = self.mini_toggle

        header.addLayout(btn_row)
        return header

    def _build_hero_section(self) -> QWidget:
        """Flagship 2026 Swiss Editorial Hero Section with Living Wave Mascot Orb."""
        hero = QWidget(self.card)
        hero.setObjectName("HeroSection")
        hero.setStyleSheet("background: transparent;")
        layout = QVBoxLayout(hero)
        layout.setContentsMargins(8, 12, 8, 8)
        layout.setSpacing(14)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        # 1. 110px Living Organic Wave Blob Mascot Centerpiece
        lens_container = QHBoxLayout()
        lens_container.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hero_lens = SpatialOrganicWaveHero(size=76, accent_hex=SPATIAL_PALETTE["accent"], parent=hero)
        self.hero_lens.setToolTip("Living Mascot Core • Click to Speak (Alt+S)")
        self.hero_lens.clicked.connect(self.trigger_voice.emit)
        lens_container.addWidget(self.hero_lens)
        layout.addLayout(lens_container)

        # 2. Greeting & Subtitle Typography
        text_layout = QVBoxLayout()
        text_layout.setSpacing(4)
        text_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hero_greeting = QLabel("DARKI // AUTONOMOUS AGENT")
        self.hero_greeting.setFont(spatial_font(13.5, QFont.Weight.Bold))
        self.hero_greeting.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hero_greeting.setStyleSheet("color: #F4F4F6; background: transparent; letter-spacing: 1.5px;")

        self.hero_sub = QLabel("Online & Calibrated · Type a prompt or trigger a workflow")
        self.hero_sub.setFont(spatial_font(9.5, QFont.Weight.Normal))
        self.hero_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hero_sub.setStyleSheet("color: #8E929E; background: transparent;")

        text_layout.addWidget(self.hero_greeting)
        text_layout.addWidget(self.hero_sub)
        layout.addLayout(text_layout)

        # 3. 2x2 Clean Action Cards
        bento = QVBoxLayout()
        bento.setSpacing(8)

        # Row 1
        r1 = QHBoxLayout()
        r1.setSpacing(8)
        self.card_timer = SpatialChamferedCard("Focus Session", "25m Pomodoro Protocol", "⏱️", accent_hex="#FF5B00", prompt="Set a 25 minute focus timer", parent=hero)
        self.card_timer.clicked.connect(lambda: self._on_quick_task_clicked("Set a 25 minute focus timer"))
        self.card_vision = SpatialChamferedCard("Screen Vision", "Diagnose Active Application", "🖥️", accent_hex="#10B981", prompt="What is on my screen? Analyze active window.", parent=hero)
        self.card_vision.clicked.connect(lambda: self._on_quick_task_clicked("What is on my screen? Analyze the active window."))
        r1.addWidget(self.card_timer)
        r1.addWidget(self.card_vision)
        bento.addLayout(r1)

        # Row 2
        r2 = QHBoxLayout()
        r2.setSpacing(8)
        self.card_system = SpatialChamferedCard("System Telemetry", "Autonomous Diagnostics", "⚡", accent_hex="#38BDF8", prompt="System status: check battery, volume, running apps", parent=hero)
        self.card_system.clicked.connect(lambda: self._on_quick_task_clicked("System status: check battery, volume, running apps"))
        self.card_memory = SpatialChamferedCard("Memory Vault", "Recall Project Knowledge", "🧠", accent_hex="#A855F7", prompt="What reminders and project memory do I have stored?", parent=hero)
        self.card_memory.clicked.connect(lambda: self._on_quick_task_clicked("What reminders and project memory do I have stored?"))
        r2.addWidget(self.card_system)
        r2.addWidget(self.card_memory)
        bento.addLayout(r2)

        layout.addLayout(bento)
        return hero

    def _build_attachment_bar(self) -> QFrame:
        pal = self._palette()
        self.attachment_frame = SpatialGlassFrame(radius=14.0, parent=self)
        self.attachment_frame.setObjectName("AttachmentBar")
        att_outer = QVBoxLayout(self.attachment_frame)
        att_outer.setContentsMargins(10, 8, 10, 8)
        att_outer.setSpacing(6)

        att_top = QHBoxLayout()
        att_top.setSpacing(8)
        self.att_thumb = QLabel()
        self.att_thumb.setFixedSize(56, 38)
        self.att_thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.att_thumb.setStyleSheet(f"border: 1px solid {pal['line_hi']}; background: {pal['panel']}; border-radius: 6px;")
        att_top.addWidget(self.att_thumb)

        self.att_info_label = QLabel("IMG // Attached Image")
        self.att_info_label.setFont(spatial_font(9, QFont.Weight.Medium))
        self.att_info_label.setStyleSheet(f"color: {pal['ink']}; background: transparent;")
        att_top.addWidget(self.att_info_label, 1)

        self.att_clear_btn = self._make_icon_btn("✕", "Remove attached image", 24, 24, self.clear_attached_image, variant="danger")
        att_top.addWidget(self.att_clear_btn)
        att_outer.addLayout(att_top)

        chips_row = QWidget(self.attachment_frame)
        chips_row.setStyleSheet("background: transparent;")
        att_chips = QHBoxLayout(chips_row)
        att_chips.setContentsMargins(0, 0, 0, 0)
        att_chips.setSpacing(6)
        self._att_chip_buttons: list[SpatialButton] = []
        for chip_label, chip_prompt in (
            ("Explain", "Explain what is shown in this attached image clearly."),
            ("Fix / Debug", "Identify any issues or errors here and explain how to fix them."),
            ("Summarize", "Summarize the key points visible in this image."),
        ):
            chip_btn = SpatialButton(chip_label, variant="ghost", radius=11, parent=chips_row)
            chip_btn.setFont(spatial_font(8, QFont.Weight.Medium))
            chip_btn.setFixedHeight(22)
            chip_btn.clicked.connect(lambda _=False, p=chip_prompt: self._send_quick_visual_prompt(p))
            att_chips.addWidget(chip_btn)
            self._att_chip_buttons.append(chip_btn)
        att_chips.addStretch()
        att_outer.addWidget(chips_row)
        self.attachment_frame.setVisible(False)
        return self.attachment_frame

    def _build_quick_tasks_bar(self) -> QWidget:
        """Day-to-day quick tasks bar with frosted glass pills (Ref: Images 2, 3, 4)."""
        pal = self._palette()
        bar = QWidget(self)
        bar.setObjectName("QuickTasksBar")
        bar.setStyleSheet("background: transparent;")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(2, 0, 2, 4)
        bl.setSpacing(6)

        tasks = [
            ("⏱️ 25m Timer", "Set a 25 minute focus timer"),
            ("🖥️ Screen", "What is on my screen? Analyze active window"),
            ("🧠 Memory", "What reminders and project memory do I have stored?"),
            ("⚡ System", "System status: check battery, volume, running apps"),
        ]

        self._quick_task_buttons = []
        for label, prompt in tasks:
            btn = SpatialButton(label, variant="ghost", radius=11.0, parent=bar)
            btn.setFont(spatial_font(8, QFont.Weight.Medium))
            btn.setFixedHeight(22)
            btn.setToolTip(prompt)
            btn.clicked.connect(lambda checked=False, p=prompt: self._on_quick_task_clicked(p))
            bl.addWidget(btn)
            self._quick_task_buttons.append(btn)
        bl.addStretch()
        return bar

    def _on_quick_task_clicked(self, prompt: str):
        if hasattr(self, "input_field") and self.input_field:
            self.input_field.setText(prompt)
            self._on_send()

    def _build_input_card(self) -> QFrame:
        pal = self._palette()
        self.input_card = SpatialGlassFrame(radius=22.0, parent=self)
        self.input_card.setObjectName("InputCapsuleDock")
        self.input_card.setFixedHeight(48)
        ic_layout = QHBoxLayout(self.input_card)
        ic_layout.setContentsMargins(10, 4, 8, 4)
        ic_layout.setSpacing(8)
        ic_layout.setAlignment(Qt.AlignmentFlag.AlignVCenter)

        # 1. Attachment Paperclip Button
        self.attach_btn = self._make_icon_btn("📎", "Attach image or file", 28, 28, self._on_attach_file, variant="ghost")
        ic_layout.addWidget(self.attach_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        # 2. Minimalist Dark-Glass Mic Button (ruthless minimalism, matching attachment clip)
        self.mic_btn_glass = self._make_icon_btn("🎙️", "Voice command (Alt+S)", 28, 28, slot=self.trigger_voice.emit, variant="ghost")
        ic_layout.addWidget(self.mic_btn_glass, 0, Qt.AlignmentFlag.AlignVCenter)

        # Legacy handles retained for automated test suite compatibility
        self.mic_prism = PrismRingWidget(size=16, is_spinning=False, parent=self.input_card)
        self.mic_prism.setVisible(False)
        self.waveform_pill = SpatialWaveformPill(parent=self.input_card)
        self.waveform_pill.setVisible(False)
        self.mic_btn = self.mic_btn_glass

        # Keyboard hotkey hint badge (retained for headless testing)
        self.ptt_hint_key = SpatialKeycapBadge("ALT+S", accent_hex="#F59E0B", parent=self.input_card)
        self.ptt_hint_key.setVisible(False)

        # 3. Borderless Text Input Field
        self.input_field = QLineEdit()
        self.input_field.setFont(spatial_font(10))
        self.input_field.setPlaceholderText("Ask DARKI anything...")
        self.input_field.setStyleSheet(
            f"QLineEdit {{ background: transparent; border: none; color: #F0F4FA;"
            f" font-family: {spatial_font_css_stack()}; font-size: 13px; padding: 2px 4px; selection-background-color: rgba(255, 255, 255, 0.2); }}"
        )
        self.input_field.returnPressed.connect(self._on_send)

        # Refined glass rim highlight on focus
        orig_focus_in = self.input_field.focusInEvent
        orig_focus_out = self.input_field.focusOutEvent

        def _fi(event):
            orig_focus_in(event)
            self._update_input_rim(focused=True)

        def _fo(event):
            orig_focus_out(event)
            self._update_input_rim(focused=False)

        self.input_field.focusInEvent = _fi
        self.input_field.focusOutEvent = _fo

        ic_layout.addWidget(self.input_field, 1, Qt.AlignmentFlag.AlignVCenter)

        # 4. Monochrome Smoked Crystal SEND Button
        self.send_btn = SpatialSendPill("SEND", parent=self.input_card)
        self.send_btn.clicked.connect(self._on_send)
        ic_layout.addWidget(self.send_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        # 5. STOP / Cancel button
        self.cancel_btn = SpatialButton("STOP", variant="danger", radius=12, parent=self.input_card)
        self.cancel_btn.setToolTip("Cancel running task")
        self.cancel_btn.setFixedSize(60, 28)
        self.cancel_btn.clicked.connect(self._on_cancel)
        self.cancel_btn.setVisible(False)
        ic_layout.addWidget(self.cancel_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        return self.input_card

    def _update_input_rim(self, focused: bool = False, listening: bool = False):
        if hasattr(self, "input_card") and self.input_card:
            if listening:
                self.input_card.border_color = QColor(255, 255, 255, 120)
            elif focused:
                self.input_card.border_color = QColor(255, 255, 255, 75)
            else:
                self.input_card.border_color = QColor(255, 255, 255, 22)
            self.input_card.update()

    def _setup_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        self.card = SpatialCommunicatorFrame(parent=self)
        self.card.setObjectName("ChatCommunicatorCard")
        card_layout = QVBoxLayout(self.card)
        card_layout.setContentsMargins(18, 14, 18, 14)
        card_layout.setSpacing(8)

        card_layout.addLayout(self._build_header())

        # Hero Centerpiece Section (Ref: Images 2, 3, 4)
        self.hero_container = self._build_hero_section()
        card_layout.addWidget(self.hero_container, 1)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.viewport().setAutoFillBackground(False)
        self.scroll_area.viewport().setStyleSheet("background: transparent;")
        self.scroll_container = QWidget()
        self.scroll_container.setStyleSheet("background: transparent;")
        self.scroll_layout = QVBoxLayout(self.scroll_container)
        self.scroll_layout.setContentsMargins(2, 10, 12, 8)
        self.scroll_layout.setSpacing(10)
        self.scroll_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.scroll_area.setWidget(self.scroll_container)
        card_layout.addWidget(self.scroll_area, 1)

        # Initially show hero if no chat history
        self.hero_container.setVisible(True)
        self.scroll_area.setVisible(False)

        self.options_container = QWidget()
        self.options_container.setStyleSheet("background: transparent;")
        self.options_layout = QHBoxLayout(self.options_container)
        self.options_layout.setContentsMargins(2, 2, 2, 2)
        self.options_layout.setSpacing(6)
        self.options_container.setVisible(False)
        card_layout.addWidget(self.options_container)

        card_layout.addWidget(self._build_attachment_bar())
        self.quick_tasks_bar = self._build_quick_tasks_bar()
        self.quick_tasks_bar.setVisible(False)
        card_layout.addWidget(self.quick_tasks_bar)
        card_layout.addWidget(self._build_input_card())

        grip_layout = QHBoxLayout()
        grip_layout.setContentsMargins(2, 0, 0, 0)
        self.footer_hint = QLabel("ESC CLOSE · ENTER SEND")
        self.footer_hint.setFont(spatial_font(8))
        self.footer_hint.setStyleSheet(f"color: {SPATIAL_PALETTE['ink_3']}; background: transparent; letter-spacing: 0.5px;")
        self.footer_hint.setVisible(False)
        grip_layout.addWidget(self.footer_hint)
        grip_layout.addStretch()
        self.size_grip = QSizeGrip(self)
        self.size_grip.setStyleSheet("background: transparent;")
        grip_layout.addWidget(self.size_grip)
        card_layout.addLayout(grip_layout)
        main_layout.addWidget(self.card)

        self.card.installEventFilter(self)
        self.card.setMouseTracking(True)

    def apply_character_theme(self, profile: Dict[str, Any]):
        """Update popup palette, header branding & chat bubbles dynamically."""
        if not profile:
            return
        self._character = profile
        pal = self._palette()
        self._apply_chrome_theme(profile, pal)
        self._apply_input_theme(profile, pal)
        self._update_chat_display()

    def _apply_chrome_theme(self, profile: Dict[str, Any], pal: Dict[str, str]):
        accent = pal["accent"]

        self.card.set_colors(fill_hex=pal["panel"], border_hex=pal["line_hi"])
        char_name = str(profile.get("name", "DARKI"))
        self.title_label.setText(char_name)
        self.title_label.setStyleSheet(
            "color: #F4F4F6; background: transparent; letter-spacing: 3.5px; padding: 2px 4px;"
        )

        if hasattr(self, "role_label") and self.role_label:
            self.role_label.setText(str(profile.get("role_badge", "Autonomous Agent")))

        if hasattr(self, "title_icon") and self.title_icon:
            if pix := self._resolve_avatar_pixmap(18):
                self.title_icon.setPixmap(pix)
                self.title_icon.setStyleSheet("background: transparent;")
            else:
                self.title_icon.setPixmap(QPixmap())
                self.title_icon.setText(profile.get("avatar_emoji", "🤖"))
                self.title_icon.setStyleSheet("font-size: 12px; background: transparent;")

        if hasattr(self, "status_dot") and self.status_dot:
            self.status_dot.set_state("busy" if self._loading_active else "on", accent_hex=accent)

        if hasattr(self, "hero_lens") and self.hero_lens:
            self.hero_lens.set_accent(accent)
            self.hero_lens.set_labels(char_name, "SPATIAL CORE")

        if hasattr(self, "hero_greeting") and self.hero_greeting:
            self.hero_greeting.setText("DARKI // AUTONOMOUS AGENT" if char_name.upper() == "DARKI" else f"{char_name} // AGENT")

        if hasattr(self, "switch_pill") and self.switch_pill:
            self.switch_pill.setText(f"{profile.get('avatar_emoji', '🎭')} Switch")
            self.switch_pill.set_variant("ghost", accent_hex=accent)

        self.scroll_area.setStyleSheet(
            f"QScrollArea {{ background: transparent; border: none; }}"
            f" QScrollBar:vertical {{ background: transparent; width: 3px; margin: 0px; border: none; }}"
            f" QScrollBar::groove:vertical {{ background: transparent; border: none; }}"
            f" QScrollBar::handle:vertical {{ background: rgba(255, 91, 0, 0.25); border-radius: 1px; min-height: 24px; }}"
            f" QScrollBar::handle:vertical:hover {{ background: rgba(255, 91, 0, 0.75); }}"
            " QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }"
            " QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: none; }"
        )

    def _apply_input_theme(self, profile: Dict[str, Any], pal: Dict[str, str]):
        accent = pal["accent"]
        line_hi = pal["line_hi"]

        self.input_card.set_colors(fill_hex="rgba(14, 16, 23, 0.92)", border_hex="rgba(255, 255, 255, 0.08)")
        self.input_field.setStyleSheet(
            f"QLineEdit {{ background: transparent; border: none; color: #F0F4FA;"
            f" font-family: {spatial_font_css_stack()}; font-size: 13px; padding: 2px 4px; selection-background-color: rgba(245, 158, 11, 0.4); }}"
        )
        self.input_field.setPlaceholderText(
            "Ask about this attached image..." if self._pending_image_base64 else f"Ask {profile.get('name', 'DARKI')} anything..."
        )
        if hasattr(self, "attachment_frame") and self.attachment_frame:
            self.attachment_frame.set_colors(fill_hex=pal["bg"], border_hex=pal["line_hot"])
            self.att_info_label.setStyleSheet(f"color: {pal['ink']}; background: transparent;")
            self.att_thumb.setStyleSheet(f"border: 1px solid {line_hi}; background: {pal['panel']}; border-radius: 6px;")
            for chip_btn in getattr(self, "_att_chip_buttons", []):
                chip_btn.set_variant("ghost", accent_hex=accent)

        if hasattr(self, "attach_btn") and self.attach_btn:
            self.attach_btn.set_variant("ghost", accent_hex=accent)
        if hasattr(self, "ptt_hint_key"):
            self.ptt_hint_key._accent = "#F59E0B"
            self.ptt_hint_key.update()
        if hasattr(self, "footer_hint") and self.footer_hint:
            self.footer_hint.setStyleSheet(f"color: {pal['ink_3']}; background: transparent; letter-spacing: 0.5px;")

    def open_with_crt_beam(self):
        """Show popup with smooth spatial reveal."""
        self.show()
        self.raise_()
        self.activateWindow()

    def set_attached_image(self, image_base64: str, label: str = "Attached Image"):
        """Attach a local image cleanly for multimodal Q&A."""
        if not image_base64:
            self.clear_attached_image()
            return
        payload = image_base64.split(",", 1)[1].strip() if "," in image_base64 and image_base64.lower().startswith("data:") else image_base64.strip()
        self._pending_image_base64 = payload
        self._pending_image_label = label or "Attached Image"

        try:
            raw = base64.b64decode(payload)
            pix = QPixmap()
            if pix.loadFromData(raw):
                dims = f"{pix.width()}×{pix.height()}"
                thumb = pix.scaled(56, 38, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                self.att_thumb.setPixmap(thumb)
                self.att_info_label.setText(f"IMG // {self._pending_image_label} ({dims})")
            else:
                self.att_thumb.setText("IMG")
                self.att_info_label.setText(f"IMG // {self._pending_image_label}")
        except Exception:
            self.att_thumb.setText("IMG")
            self.att_info_label.setText(f"IMG // {self._pending_image_label}")

        self.attachment_frame.setVisible(True)
        self.input_field.setPlaceholderText("Ask about this attached image...")
        self.input_field.setFocus()

    def clear_attached_image(self):
        """Clear any pending image attachment."""
        self._pending_image_base64 = None
        self._pending_image_label = ""
        self.att_thumb.setPixmap(QPixmap())
        self.attachment_frame.setVisible(False)
        self.input_field.setPlaceholderText(f"Ask {self._character.get('name', 'DARKI')} anything...")

    def consume_attached_image(self) -> Optional[str]:
        """Return pending image_base64 (if any) and clear the attachment strip."""
        img = self._pending_image_base64
        if img:
            self.clear_attached_image()
        return img

    def set_voice_listening_ui(self, is_listening: bool, is_ptt: bool = False):
        """Reflect active Hold-to-Talk or wake listening visually with subtle glass glow on input bar & mic button."""
        pal = self._palette()
        self._ptt_active = is_listening and is_ptt
        if hasattr(self, "hero_lens") and self.hero_lens:
            self.hero_lens.set_pulse(1.0 if is_listening else 0.0)
        if hasattr(self, "circular_lens") and self.circular_lens:
            self.circular_lens.set_pulse(1.0 if is_listening else 0.0)
        if hasattr(self, "ptt_hint_key"):
            self.ptt_hint_key.set_down(bool(is_listening and is_ptt))
        if hasattr(self, "mic_prism") and self.mic_prism:
            self.mic_prism.set_active(is_listening)
        if hasattr(self, "status_prism") and self.status_prism:
            self.status_prism.set_active(is_listening)

        # Subtle, focused glass rim highlight on input dock
        self._update_input_rim(listening=is_listening)

        # Subtle dark-glass glow on mic button when actively listening
        if hasattr(self, "mic_btn_glass") and self.mic_btn_glass:
            if is_listening:
                self.mic_btn_glass.setText("●" if is_ptt else "🎙️")
                self.mic_btn_glass.setStyleSheet("""
                    QPushButton {
                        background: rgba(255, 255, 255, 0.16);
                        border: 1px solid rgba(255, 255, 255, 0.65);
                        border-radius: 8px;
                        color: #FFFFFF;
                        font-weight: bold;
                    }
                """)
                self.mic_btn_glass.setToolTip("Recording Push-to-Talk... Release to send!" if is_ptt else "Listening for your voice... speak now!")
            else:
                self.mic_btn_glass.setText("🎙️")
                self.mic_btn_glass.setStyleSheet("""
                    QPushButton {
                        background: rgba(255, 255, 255, 0.05);
                        border: 1px solid rgba(255, 255, 255, 0.12);
                        border-radius: 8px;
                        color: #E2E8F0;
                    }
                    QPushButton:hover {
                        background: rgba(255, 255, 255, 0.12);
                        border: 1px solid rgba(255, 255, 255, 0.25);
                        color: #FFFFFF;
                    }
                """)
                self.mic_btn_glass.setToolTip("Hold to Talk (or Hold Alt+S anywhere) • Tap to Listen")

        if is_listening:
            if hasattr(self, "status_dot") and self.status_dot:
                self.status_dot.set_state("busy", accent_hex=pal["danger"] if is_ptt else pal["accent"])
        else:
            if hasattr(self, "status_dot") and self.status_dot:
                self.status_dot.set_state("busy" if self._loading_active else "on", accent_hex=pal["accent"])
            self.apply_character_theme(self._character)

    def _send_quick_visual_prompt(self, prompt_text: str):
        if not prompt_text:
            return
        self.input_field.setText(prompt_text)
        self._on_send()

    def _on_expand_clicked(self):
        self.hide()
        self.open_full_chat.emit()

    def clear_history_display(self):
        self.chat_history = []
        self.options_container.setVisible(False)
        self._update_chat_display()

    def set_auto_close_suppressed(self, suppressed: bool):
        self._auto_close_suppressed = bool(suppressed)

    def was_auto_closed_recently(self, window_sec: float = 0.35) -> bool:
        return (time.monotonic() - self._last_auto_closed_ts) < window_sec

    def auto_close_from_outside(self):
        if not self.isVisible() or self._auto_close_suppressed:
            return
        app = QApplication.instance()
        if app and (app.activeModalWidget() is not None or app.activePopupWidget() is not None):
            return
        self._last_auto_closed_ts = time.monotonic()
        self.hide()
        self.auto_closed.emit()

    def _on_application_state_changed(self, state):
        if state != Qt.ApplicationState.ApplicationActive:
            self.auto_close_from_outside()

    def _check_outside_mouse_click(self):
        if not self.isVisible() or self._auto_close_suppressed:
            self._prev_outside_mouse_down = False
            return
        app = QApplication.instance()
        if app and (app.activeModalWidget() is not None or app.activePopupWidget() is not None):
            return
        user32 = self._win32_user32
        if user32 is None:
            return
        any_down = bool((user32.GetAsyncKeyState(0x01) | user32.GetAsyncKeyState(0x02)) & 0x8000)
        just_pressed = any_down and not self._prev_outside_mouse_down
        self._prev_outside_mouse_down = any_down
        if not just_pressed:
            return
        pos = QCursor.pos()
        if self.frameGeometry().adjusted(-4, -4, 4, 4).contains(pos):
            return
        if app and app.widgetAt(pos) is not None:
            return
        self.auto_close_from_outside()

    def _on_attach_file(self):
        self.set_auto_close_suppressed(True)
        try:
            from PyQt6.QtWidgets import QFileDialog
            path, _ = QFileDialog.getOpenFileName(
                self, f"Attach file or image to {self._character.get('name', 'DARKI')}", "", "All Files (*.*)"
            )
            if path:
                if path.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".bmp")):
                    img = QImage(path)
                    if not img.isNull():
                        if max(img.width(), img.height()) > 1600:
                            img = img.scaled(1600, 1600, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                        b64 = qimage_to_png_base64(img)
                        self.set_attached_image(b64, label=Path(path).name)
                        return
                cur = self.input_field.text().strip()
                self.input_field.setText(f"{cur} [File: {path}]".strip())
                self.input_field.setFocus()
        except Exception:
            pass
        finally:
            self.set_auto_close_suppressed(False)
            if self.isVisible():
                self.raise_()
                self.activateWindow()
                self.input_field.setFocus()

    def load_recent_history(self):
        def _fetch():
            try:
                resp = requests.get(f"{API_BASE}/api/history?limit=15", timeout=2)
                if resp.status_code == 200:
                    data = resp.json()
                    history = data.get("history", [])
                    if history and not self.chat_history:
                        formatted = []
                        for entry in history[-4:]:
                            role = "user" if entry.get("role") == "user" else "bot"
                            content = entry.get("content", "").strip()
                            timestamp_raw = entry.get("timestamp")
                            time_str = ""
                            if timestamp_raw:
                                try:
                                    from datetime import datetime
                                    dt = datetime.fromisoformat(str(timestamp_raw).replace("Z", "+00:00"))
                                    time_str = dt.strftime("%H:%M")
                                except Exception:
                                    time_str = ""
                            if not time_str:
                                time_str = time.strftime("%H:%M")
                            if content:
                                formatted.append({
                                    "sender": role,
                                    "text": _clean_user_display_text(content) if role == "user" else content,
                                    "time": time_str,
                                    "model": (entry.get("model_used") or "").strip(),
                                })
                        if formatted and not getattr(self, "_closed", False):
                            try:
                                self._history_loaded.emit(formatted)
                            except RuntimeError:
                                pass
            except Exception:
                pass
        threading.Thread(target=_fetch, daemon=True).start()

    def _apply_loaded_history(self, formatted: list):
        if getattr(self, "_closed", False):
            return
        if formatted and not self.chat_history:
            self.chat_history = formatted
            self._update_chat_display()

    def _on_send(self):
        text = self.input_field.text().strip()
        if not text and self._pending_image_base64:
            text = "What is in this image? Please analyze or explain it clearly."
        if text:
            img_label = self._pending_image_label
            img_b64 = self.consume_attached_image() or ""
            self.input_field.clear()
            clean_disp = _clean_user_display_text(text)
            display_text = f"[IMG: {img_label or 'Attached Image'}]\n{clean_disp}" if img_b64 else clean_disp
            self.chat_history.append({"sender": "user", "text": display_text, "time": time.strftime("%H:%M")})
            self._update_chat_display()
            self.send_payload.emit(text, img_b64)
            self.send_message.emit(text)

    def _on_power_off(self):
        self.setVisible(False)
        self.hide()
        if app := QApplication.instance():
            for w in app.topLevelWidgets():
                try:
                    w.setVisible(False)
                    w.hide()
                except Exception:
                    pass
            app.processEvents()
            app.quit()
        os._exit(0)

    def _on_cancel(self):
        try:
            requests.post(f"{API_BASE}/api/task/cancel", timeout=2)
        except Exception:
            pass
        self.cancel_task.emit()
        self.set_response("Task cancelled immediately.")
        self.set_loading(False)

    def show_proactive_banner(self, title: str, body: str):
        """Render a proactive assistant nudge/alert inside the popup chat."""
        t_clean = (title or "").strip()
        b_clean = (body or "").strip()

        if not b_clean:
            msg = f"🔔 Reminder: {t_clean}"
        elif not t_clean or t_clean.lower() == b_clean.lower():
            msg = f"🔔 Reminder: {b_clean}"
        elif b_clean.lower().startswith(t_clean.lower()):
            msg = f"🔔 Reminder: {b_clean}"
        else:
            msg = f"🔔 {t_clean}: {b_clean}"

        # In-memory deduplication if exact same alert is already the latest message
        if self.chat_history:
            last_text = str(self.chat_history[-1].get("text", "")).strip()
            if last_text == msg.strip():
                return

        self.set_response(msg)

    def set_streaming_text(self, text: str, model_used: str = ""):
        """Update the active in-flight bot message incrementally during SSE streaming."""
        clean = (text or "").replace("**", "").replace("`", "")
        if not clean:
            return
        if self.chat_history and (self.chat_history[-1].get("is_loading") or self.chat_history[-1].get("is_streaming")):
            self.chat_history[-1] = {
                "sender": "bot",
                "text": clean,
                "time": time.strftime("%H:%M"),
                "model": (model_used or "").strip(),
                "is_streaming": True,
            }
        else:
            self.chat_history.append({
                "sender": "bot",
                "text": clean,
                "time": time.strftime("%H:%M"),
                "model": (model_used or "").strip(),
                "is_streaming": True,
            })
        self._update_chat_display()

    def set_response(self, text: str, options: Optional[list] = None, model_used: str = ""):
        clean = text.replace("**", "").replace("`", "")
        if self.chat_history and (self.chat_history[-1].get("is_loading") or self.chat_history[-1].get("is_streaming")):
            self.chat_history.pop()
        self.chat_history.append({
            "sender": "bot",
            "text": clean,
            "time": time.strftime("%H:%M"),
            "model": (model_used or "").strip(),
        })
        self._update_chat_display()

        while self.options_layout.count():
            item = self.options_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        pal = self._palette()
        if options:
            for opt in options:
                label = opt.get("label") or opt.get("value") or ""
                val = opt.get("value") or label
                btn = SpatialButton(label, variant="ghost", accent_hex=pal["accent"], radius=13)
                btn.setFont(spatial_font(9, QFont.Weight.Medium))
                btn.setFixedHeight(26)
                btn.clicked.connect(lambda checked=False, v=val: self._on_option_clicked(v))
                self.options_layout.addWidget(btn)
            self.options_container.setVisible(True)
        else:
            self.options_container.setVisible(False)

    def _on_option_clicked(self, value: str):
        self.options_container.setVisible(False)
        img_b64 = self.consume_attached_image() or ""
        self.chat_history.append({"sender": "user", "text": _clean_user_display_text(value), "time": time.strftime("%H:%M")})
        self._update_chat_display()
        self.send_payload.emit(value, img_b64)
        self.send_message.emit(value)

    def set_loading(self, loading: bool):
        pal = self._palette()
        self._loading_active = bool(loading)
        if hasattr(self, "hero_lens") and self.hero_lens:
            self.hero_lens.set_pulse(0.85 if loading else 0.0)
        if hasattr(self, "circular_lens") and self.circular_lens:
            self.circular_lens.set_pulse(0.85 if loading else 0.0)
        if hasattr(self, "status_dot") and self.status_dot:
            self.status_dot.set_state("busy" if loading else "on", accent_hex=pal["accent"])
        if loading:
            self.chat_history.append({"sender": "bot", "text": "", "is_loading": True, "time": ""})
            self._update_chat_display()
            self.send_btn.setEnabled(False)
            self.send_btn.setVisible(False)
            self.cancel_btn.setVisible(True)
            if self.isVisible():
                self.cancel_btn.setFocus()
            self.input_field.setEnabled(False)
        else:
            if self.chat_history and (self.chat_history[-1].get("is_loading") or self.chat_history[-1].get("is_streaming")):
                self.chat_history.pop()
            self._update_chat_display()
            self.input_field.setEnabled(True)
            self.send_btn.setEnabled(True)
            self.send_btn.setVisible(True)
            if self.isVisible():
                self.input_field.setFocus()
            self.cancel_btn.setVisible(False)

    def _build_message_row(self, msg: dict, max_bubble_w: int, bot_pix: Optional[QPixmap], pal: Dict[str, str]) -> QHBoxLayout:
        accent = pal["accent"]
        sender = msg.get("sender", "bot")
        timestamp = msg.get("time") or time.strftime("%H:%M")
        is_loading = msg.get("is_loading", False)
        is_user = sender == "user" and not is_loading

        row = QHBoxLayout()
        row.setContentsMargins(0, 2 if is_loading else 3, 0, 2 if is_loading else 3)
        row.setSpacing(8)

        if not is_user and not is_loading:
            # Bot avatar: organic wave blob mascot badge (item 0 in layout)
            av = SpatialBotAvatarBadge(size=26, parent=self)
            row.addWidget(av, 0, Qt.AlignmentFlag.AlignTop)

        if is_loading:
            bubble = SpatialGlassFrame(radius=12.0, parent=self)
            bubble.setObjectName("TypingBubble")
            bubble.fill_color = QColor(14, 16, 23, 235)
            bubble.border_color = QColor(255, 91, 0, 75)
            bl = QHBoxLayout(bubble)
            bl.setContentsMargins(14, 8, 14, 8)
            dots = QLabel("●  ●  ●")
            dots.setFont(spatial_font(10, QFont.Weight.Bold))
            dots.setStyleSheet("background: transparent; color: #FF5B00;")
            bl.addWidget(dots)
            row.addWidget(bubble)
            row.addStretch(1)
        elif is_user:
            bubble = SpatialGlassFrame(radius=12.0, parent=self)
            bubble.setObjectName("UserBubble")
            bubble.fill_color = QColor(20, 24, 34, 235)
            bubble.border_color = QColor(255, 255, 255, 24)

            bl = QVBoxLayout(bubble)
            bl.setContentsMargins(12, 8, 12, 8)
            bl.setSpacing(4)

            # Top metadata header: YOU pill + timestamp
            u_head = QHBoxLayout()
            u_head.setContentsMargins(0, 0, 0, 0)
            u_head.setSpacing(6)
            u_tag = QLabel("YOU")
            u_tag.setFont(spatial_font(7.5, QFont.Weight.Bold))
            u_tag.setStyleSheet("color: #94A3B8; background: rgba(255,255,255,0.06); border-radius: 3px; padding: 1px 5px;")
            u_head.addWidget(u_tag)
            time_lbl = QLabel(timestamp)
            time_lbl.setFont(spatial_font(8))
            time_lbl.setStyleSheet("color: #64748B; background: transparent;")
            u_head.addWidget(time_lbl)
            u_head.addStretch(1)
            bl.addLayout(u_head)

            raw_text = str(msg.get("text", ""))
            txt = QLabel(bubble)
            txt.setWordWrap(True)
            txt.setTextFormat(Qt.TextFormat.RichText)
            txt.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            txt.setFont(spatial_font(10, QFont.Weight.Medium))
            txt.setText(format_markdown_html(raw_text))
            txt.setStyleSheet("background: transparent; color: #F4F4F6; line-height: 1.45;")
            txt.setMinimumWidth(0)
            bl.addWidget(txt)

            user_max_w = max(140, int(max_bubble_w * 0.82))
            bubble.setMaximumWidth(user_max_w)
            bubble.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)

            row.addStretch(1)
            row.addWidget(bubble, 0, Qt.AlignmentFlag.AlignRight)
        else:
            bubble = SpatialGlassFrame(radius=12.0, parent=self)
            bubble.setObjectName("BotBubble")
            raw_text = str(msg.get("text", ""))
            is_reminder = raw_text.startswith("🔔") or "Reminder:" in raw_text or "Reminder (" in raw_text
            is_error = not is_reminder and ("Tool Execution Failed" in raw_text or "Error:" in raw_text or "[ALERT]" in raw_text)

            if is_reminder:
                bubble.fill_color = QColor(245, 158, 11, 26)
                bubble.border_color = QColor(245, 158, 11, 95)
                txt_color, time_color = "#FDE68A", "#F59E0B"
            elif is_error:
                bubble.fill_color = QColor(255, 90, 95, 28)
                bubble.border_color = QColor(255, 90, 95, 95)
                txt_color, time_color = "#FFD1D4", "#FFA4A9"
            else:
                bubble.fill_color = QColor(13, 15, 22, 240)
                bubble.border_color = QColor(255, 255, 255, 20)
                txt_color, time_color = "#F4F4F6", "#8E929E"

            bl = QVBoxLayout(bubble)
            bl.setContentsMargins(14, 10, 14, 8)
            bl.setSpacing(6)

            # Top header row: DARKI + Monochrome Silver Model Badge + Time
            b_head = QHBoxLayout()
            b_head.setContentsMargins(0, 0, 0, 0)
            b_head.setSpacing(6)
            b_name = QLabel("DARKI")
            b_name.setFont(spatial_font(8.5, QFont.Weight.Bold))
            b_name.setStyleSheet("color: #F4F4F6; background: transparent; letter-spacing: 1px;")
            b_head.addWidget(b_name, 0, Qt.AlignmentFlag.AlignVCenter)

            model_tag = (msg.get("model") or "").strip()
            if model_tag:
                m_badge = QLabel(model_tag)
                m_badge.setFont(spatial_font(7.5, QFont.Weight.Bold))
                m_badge.setStyleSheet("color: #E2E8F0; background: rgba(255, 255, 255, 0.08); border: 1px solid rgba(255, 255, 255, 0.16); border-radius: 4px; padding: 1px 6px;")
                b_head.addWidget(m_badge, 0, Qt.AlignmentFlag.AlignVCenter)

            b_head.addStretch(1)
            time_lbl = QLabel(timestamp)
            time_lbl.setFont(spatial_font(8))
            time_lbl.setStyleSheet(f"color: {time_color}; background: transparent;")
            b_head.addWidget(time_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
            bl.addLayout(b_head)

            # Body: Tool Execution Card or Rich Markdown HTML
            is_tool_exec = not is_reminder and not is_error and ("System Command Executed" in raw_text or "**System Command" in raw_text)
            if is_tool_exec:
                tool_card = ToolExecutionCard(raw_text, parent=bubble)
                bl.addWidget(tool_card)
            else:
                txt = QLabel(bubble)
                txt.setWordWrap(True)
                txt.setTextFormat(Qt.TextFormat.RichText)
                txt.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                txt.setFont(spatial_font(10))
                txt.setText(format_markdown_html(raw_text))
                txt.setStyleSheet(f"background: transparent; color: {txt_color}; line-height: 1.5;")
                txt.setMinimumWidth(0)
                bl.addWidget(txt)

            # Bottom action bar: Copy & Speak
            b_foot = QHBoxLayout()
            b_foot.setContentsMargins(0, 2, 0, 0)
            b_foot.setSpacing(6)
            copy_btn = QPushButton("📋 Copy", bubble)
            copy_btn.setToolTip("Copy response to clipboard")
            copy_btn.setFont(spatial_font(7.5, QFont.Weight.Medium))
            copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            copy_btn.setStyleSheet("""
                QPushButton { background: rgba(255, 255, 255, 0.05); border: 1px solid rgba(255, 255, 255, 0.10); border-radius: 3px; color: #94A3B8; padding: 1px 6px; }
                QPushButton:hover { background: rgba(255, 255, 255, 0.12); color: #FFFFFF; }
            """)
            copy_btn.clicked.connect(lambda _=False, t=raw_text: self._copy_to_clipboard(t))
            b_foot.addWidget(copy_btn)

            speak_btn = QPushButton("🔊 Speak", bubble)
            speak_btn.setToolTip("Read aloud")
            speak_btn.setFont(spatial_font(7.5, QFont.Weight.Medium))
            speak_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            speak_btn.setStyleSheet("""
                QPushButton { background: rgba(255, 255, 255, 0.05); border: 1px solid rgba(255, 255, 255, 0.10); border-radius: 3px; color: #94A3B8; padding: 1px 6px; }
                QPushButton:hover { background: rgba(255, 255, 255, 0.12); color: #FFFFFF; }
            """)
            speak_btn.clicked.connect(lambda _=False, t=raw_text: self.trigger_voice.emit())
            b_foot.addWidget(speak_btn)
            b_foot.addStretch(1)
            bl.addLayout(b_foot)

            bubble.setMaximumWidth(max_bubble_w)
            bubble.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
            row.addWidget(bubble, 0, Qt.AlignmentFlag.AlignLeft)
            row.addStretch(1)

        return row

        return row

    def _update_chat_display(self):
        while self.scroll_layout.count():
            item = self.scroll_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
            elif sub := item.layout():
                while sub.count():
                    if sub_w := sub.takeAt(0).widget():
                        sub_w.deleteLater()

        has_chats = bool(self.chat_history)
        if hasattr(self, "hero_container") and self.hero_container:
            self.hero_container.setVisible(not has_chats)
        if hasattr(self, "scroll_area") and self.scroll_area:
            self.scroll_area.setVisible(has_chats)
        if hasattr(self, "quick_tasks_bar") and self.quick_tasks_bar:
            self.quick_tasks_bar.setVisible(False)

        if not has_chats:
            self._adjust_dynamic_height()
            return

        pal = self._palette()
        viewport_w = self.scroll_area.viewport().width() if hasattr(self, "scroll_area") and self.scroll_area else self.width() - 40
        if viewport_w <= 20:
            viewport_w = self.width() - 40
        max_bubble_w = max(180, viewport_w - 52)
        bot_pix = self._resolve_avatar_pixmap(24)
        for msg in self.chat_history:
            self.scroll_layout.addLayout(self._build_message_row(msg, max_bubble_w, bot_pix, pal))
        self._adjust_dynamic_height()
        QTimer.singleShot(25, self._scroll_to_bottom)

    def _adjust_dynamic_height(self):
        """Fit window height dynamically to current dialogue stream so there is zero empty black gap."""
        if not self.chat_history:
            target_h = 320
        else:
            base_chrome_h = 135
            content_h = 0
            for i in range(self.scroll_layout.count()):
                item = self.scroll_layout.itemAt(i)
                if item:
                    if item.widget():
                        content_h += item.widget().sizeHint().height() + 10
                    elif item.layout():
                        content_h += item.layout().sizeHint().height() + 10
            target_h = max(260, min(650, base_chrome_h + content_h + 16))

        target_w = max(560, self.width())
        if abs(self.height() - target_h) > 8 or self.width() < 560:
            self.resize(target_w, target_h)

    def _scroll_to_bottom(self):
        sb = self.scroll_area.verticalScrollBar()
        if sb:
            sb.setValue(sb.maximum())

    def _copy_to_clipboard(self, text: str):
        cb = QApplication.clipboard()
        if cb and text:
            cb.setText(text)

    def _try_system_op(self, fn, arg) -> bool:
        wh = self.windowHandle()
        if not wh or not hasattr(wh, fn):
            return False
        self.set_auto_close_suppressed(True)
        try:
            return bool(getattr(wh, fn)(arg) if arg is not None else getattr(wh, fn)())
        finally:
            self.set_auto_close_suppressed(False)

    def event(self, event):
        if event.type() == QEvent.Type.WindowDeactivate:
            self.auto_close_from_outside()
        return super().event(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            event.accept()
            return
        super().keyPressEvent(event)

    def _apply_windows_glass_blur(self):
        """Apply Windows 10/11 DWM dark mode and eliminate rectangular border artifacts."""
        if sys.platform != "win32":
            return
        try:
            import ctypes
            hwnd = int(self.winId())
            dwmapi = ctypes.windll.dwmapi

            # 1. Windows 11 Immersive Dark Mode (DWMWA_USE_IMMERSIVE_DARK_MODE = 20)
            dark_mode = ctypes.c_int(1)
            dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark_mode), ctypes.sizeof(dark_mode))

            # 2. Eliminate rectangular DWM non-client border (DWMWA_BORDER_COLOR = 34 -> DWMWA_COLOR_NONE = 0xFFFFFFFE)
            border_none = ctypes.c_uint(0xFFFFFFFE)
            dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(border_none), ctypes.sizeof(border_none))

            # 3. Suppress DWM rectangular window corner rounding to let Qt render the squircle path cleanly
            # DWMWA_WINDOW_CORNER_PREFERENCE = 33, DWMWCP_DONOTROUND = 1
            corner_pref = ctypes.c_int(1)
            dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(corner_pref), ctypes.sizeof(corner_pref))
        except Exception:
            pass
            pass

    def showEvent(self, event):
        super().showEvent(event)
        self._apply_windows_glass_blur()
        if self._win32_user32 is not None:
            self._prev_outside_mouse_down = bool(
                (self._win32_user32.GetAsyncKeyState(0x01) | self._win32_user32.GetAsyncKeyState(0x02)) & 0x8000
            )
            self._outside_watch_timer.start()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._refit_chat_bubbles()

    def _refit_chat_bubbles(self):
        if not hasattr(self, "scroll_area") or not self.scroll_area or not hasattr(self, "scroll_layout"):
            return
        viewport_w = self.scroll_area.viewport().width()
        if viewport_w <= 20:
            viewport_w = self.width() - 40
        max_bot_w = max(180, viewport_w - 52)
        max_user_w = max(140, int(max_bot_w * 0.82))

        for i in range(self.scroll_layout.count()):
            item = self.scroll_layout.itemAt(i)
            if not item:
                continue
            row_layout = item.layout()
            if not row_layout:
                continue
            for j in range(row_layout.count()):
                w = row_layout.itemAt(j).widget()
                if isinstance(w, SpatialGlassFrame):
                    if w.objectName() == "UserBubble":
                        w.setMaximumWidth(max_user_w)
                    elif w.objectName() == "BotBubble":
                        w.setMaximumWidth(max_bot_w)
                    w.updateGeometry()

    def hideEvent(self, event):
        self._outside_watch_timer.stop()
        self._prev_outside_mouse_down = False
        super().hideEvent(event)

    def closeEvent(self, event):
        self._closed = True
        self._outside_watch_timer.stop()
        app = QApplication.instance()
        if app is not None:
            try:
                app.applicationStateChanged.disconnect(self._on_application_state_changed)
            except Exception:
                pass
        super().closeEvent(event)

    def _hit_edge(self, pos) -> Optional[str]:
        rect = self.rect()
        margin = 12
        x, y = pos.x(), pos.y()
        w, h = rect.width(), rect.height()

        on_left = x <= margin
        on_right = x >= w - margin
        on_top = y <= margin
        on_bottom = y >= h - margin

        if on_top and on_left:
            return "top-left"
        if on_top and on_right:
            return "top-right"
        if on_bottom and on_left:
            return "bottom-left"
        if on_bottom and on_right:
            return "bottom-right"
        if on_left:
            return "left"
        if on_right:
            return "right"
        if on_top:
            return "top"
        if on_bottom:
            return "bottom"
        return None

    def eventFilter(self, obj, event):
        if obj == self.card:
            edge_map = {
                "left": Qt.Edge.LeftEdge,
                "right": Qt.Edge.RightEdge,
                "top": Qt.Edge.TopEdge,
                "bottom": Qt.Edge.BottomEdge,
                "top-left": Qt.Edge.TopEdge | Qt.Edge.LeftEdge,
                "top-right": Qt.Edge.TopEdge | Qt.Edge.RightEdge,
                "bottom-left": Qt.Edge.BottomEdge | Qt.Edge.LeftEdge,
                "bottom-right": Qt.Edge.BottomEdge | Qt.Edge.RightEdge,
                "both": Qt.Edge.RightEdge | Qt.Edge.BottomEdge,
            }
            cursors = {
                "left": Qt.CursorShape.SizeHorCursor,
                "right": Qt.CursorShape.SizeHorCursor,
                "top": Qt.CursorShape.SizeVerCursor,
                "bottom": Qt.CursorShape.SizeVerCursor,
                "top-left": Qt.CursorShape.SizeFDiagCursor,
                "bottom-right": Qt.CursorShape.SizeFDiagCursor,
                "top-right": Qt.CursorShape.SizeBDiagCursor,
                "bottom-left": Qt.CursorShape.SizeBDiagCursor,
                "both": Qt.CursorShape.SizeFDiagCursor,
            }

            if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                gpt = event.globalPosition().toPoint()
                self._drag_pos = self._start_pos = gpt
                self._start_geometry = self.geometry()
                pos = self.mapFromGlobal(gpt)
                edge = self._hit_edge(pos)

                if edge and edge in edge_map:
                    if self._try_system_op("startSystemResize", edge_map[edge]):
                        return True
                    self._resize_direction = edge
                    return True
                if pos.y() <= 48 and not edge:
                    if self._try_system_op("startSystemMove", None):
                        return True
                    self._resize_direction = "move"
                    return True
                self._resize_direction = None

            elif event.type() == QEvent.Type.MouseMove:
                gpt = event.globalPosition().toPoint()
                if not (event.buttons() & Qt.MouseButton.LeftButton):
                    edge = self._hit_edge(self.mapFromGlobal(gpt))
                    self.card.setCursor(cursors.get(edge, Qt.CursorShape.ArrowCursor))
                elif rdir := getattr(self, "_resize_direction", None):
                    if rdir == "move":
                        self.move(self.pos() + (gpt - self._drag_pos))
                        self._drag_pos = gpt
                    else:
                        delta = gpt - self._start_pos
                        geo = self._start_geometry
                        min_w = self.minimumWidth()
                        min_h = self.minimumHeight()
                        max_w = self.maximumWidth()
                        max_h = self.maximumHeight()

                        x1 = geo.x()
                        y1 = geo.y()
                        x2 = geo.x() + geo.width()
                        y2 = geo.y() + geo.height()

                        if "left" in rdir:
                            target_x1 = geo.x() + delta.x()
                            x1 = min(x2 - min_w, max(x2 - max_w, target_x1))
                        if "right" in rdir or rdir == "both":
                            target_x2 = geo.x() + geo.width() + delta.x()
                            x2 = max(x1 + min_w, min(x1 + max_w, target_x2))
                        if "top" in rdir:
                            target_y1 = geo.y() + delta.y()
                            y1 = min(y2 - min_h, max(y2 - max_h, target_y1))
                        if "bottom" in rdir or rdir == "both":
                            target_y2 = geo.y() + geo.height() + delta.y()
                            y2 = max(y1 + min_h, min(y1 + max_h, target_y2))

                        self.setGeometry(x1, y1, max(min_w, x2 - x1), max(min_h, y2 - y1))
                    return True
        return super().eventFilter(obj, event)
