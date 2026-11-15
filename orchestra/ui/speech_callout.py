"""
OrchestraAI — Stepped Cyber-HUD Floating Speech Callout & Waveform Pill
=======================================================================
Renders the crisp #051214 / #78ffe2 pixel-chamfered HUD callout anchored beside
the desktop companion:
  - 20-vertex stepped pixel container + 10x6px stepped pointer tail
  - 8x8px matrix dot-grid texture & dual-pass phosphor halo
  - Doto display header + 8x8px square status LED + Martian Mono body
  - Live 7-bar mic RMS waveform pill (50x24px) during Alt+S Hold-to-Talk
  - Morphing Transcribing / Thinking dots & punctuation-aware #ffffff character landing flash
  - Win32 WDA_EXCLUDEFROMCAPTURE so screenshots exclude this HUD automatically
"""

import math
import re
from typing import Any, Dict, List, Optional

from PyQt6.QtCore import Qt, QRect, QTimer, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QCursor, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from .pixel_theme import (
    DEFAULT_PALETTE,
    LedIndicator,
    display_css_stack,
    display_font,
    mono_css_stack,
    mono_font,
    paint_dot_grid,
    paint_stepped_panel,
    resolve_theme_palette,
)


def _clean_callout_text(text: str) -> str:
    """Flatten noisy markdown syntax into crisp, readable HUD callout copy."""
    if not text:
        return ""
    cleaned = text.strip()
    cleaned = re.sub(r"<ui_widget\b[^>]*>[\s\S]*?</ui_widget\s*>", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"<details>[\s\S]*?</details>", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"```[a-zA-Z0-9_-]*\n?", "", cleaned)
    cleaned = cleaned.replace("```", "")
    cleaned = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", cleaned)
    cleaned = re.sub(r"[*_`#]", "", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def _escape_html(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("\n", "<br>")
    )


class MicWaveformPill(QWidget):
    """50x24px stepped Cyber-HUD pill displaying 7 2px-wide reactive mic bars or 3 thinking dots."""

    def __init__(self, accent_hex: str = DEFAULT_PALETTE["accent"], parent=None):
        super().__init__(parent)
        self.setFixedSize(50, 24)
        self._accent = QColor(accent_hex)
        self._mode = "bars"  # "bars" | "dots"
        self._rms = 0.0
        self._phase = 0.0
        self._bars = [0.22] * 7

    def set_accent(self, accent_hex: str) -> None:
        self._accent = QColor(accent_hex)
        self.update()

    def set_mode(self, mode: str) -> None:
        self._mode = "dots" if mode == "dots" else "bars"
        self.update()

    def set_level(self, rms: float) -> None:
        self._rms = max(0.0, min(1.0, float(rms)))
        self._phase = (self._phase + 0.55) % (2.0 * math.pi)
        base = max(0.14, self._rms)
        for i in range(7):
            env = 0.65 + 0.35 * math.sin(self._phase + i * 0.82)
            bell = 1.0 - abs(i - 3) * 0.14
            self._bars[i] = max(0.14, min(1.0, base * env * bell + 0.10))
        self.update()

    def tick_idle(self) -> None:
        self._phase = (self._phase + 0.45) % (2.0 * math.pi)
        if self._mode == "bars":
            self.set_level(self._rms * 0.85)
        else:
            self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        paint_stepped_panel(
            p,
            self.rect(),
            fill_color=QColor(DEFAULT_PALETTE["bg"]),
            border_color=self._accent,
            step=2,
            border_w=1,
        )

        if self._mode == "dots":
            active_idx = int((self._phase * 1.4) % 3)
            start_x = 12
            cy = 10
            for idx in range(3):
                col = QColor("#ffffff") if idx == active_idx else QColor(DEFAULT_PALETTE["accent_deep"])
                p.fillRect(start_x + idx * 11, cy, 4, 4, col)
            return

        # 7 bars x 2px width, 3px gap -> total 7*2 + 6*3 = 32px centered inside 50px
        start_x = 9
        mid_y = 12
        max_half = 7
        for i, level in enumerate(self._bars):
            bh = max(2, int(round(level * max_half * 2)))
            bx = start_x + i * 5
            by = mid_y - bh // 2
            col = QColor("#ffffff") if level > 0.72 else self._accent
            p.fillRect(bx, by, 2, bh, col)


class SpeechCalloutBubble(QWidget):
    """Floating stepped cyber-HUD speech callout anchored beside the companion."""

    expand_requested = pyqtSignal()
    option_selected = pyqtSignal(str)
    dismissed = pyqtSignal()

    TAIL_LEN = 12
    STEP = 2
    BODY_WIDTH = 348
    MAX_SCROLL_H = 192

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))

        self._tail_side = "left"
        self._palette = resolve_theme_palette()
        self._accent = QColor(self._palette["accent"])
        self._accent_secondary = QColor(self._palette["accent_mid"])
        self._bg_color = QColor(self._palette["panel"])
        self._pill_text = self._palette["accent_hi"]

        self._full_text = ""
        self._visible_chars = 0
        self._flash_tail = 0
        self._is_thinking = False
        self._is_listening = False
        self._is_transcribing = False
        self._thinking_phase = 0
        self._has_options = False

        self._type_timer = QTimer(self)
        self._type_timer.setInterval(20)
        self._type_timer.timeout.connect(self._advance_typewriter)

        self._think_timer = QTimer(self)
        self._think_timer.setInterval(220)
        self._think_timer.timeout.connect(self._tick_thinking)

        self._wave_timer = QTimer(self)
        self._wave_timer.setInterval(50)
        self._wave_timer.timeout.connect(self._tick_wave)

        self._auto_hide_timer = QTimer(self)
        self._auto_hide_timer.setSingleShot(True)
        self._auto_hide_timer.timeout.connect(self._on_auto_hide)

        self._setup_ui()

    def _setup_ui(self):
        self._root_layout = QVBoxLayout(self)
        self._root_layout.setContentsMargins(self.TAIL_LEN + 14, 10, 14, 10)
        self._root_layout.setSpacing(6)

        hdr_row = QHBoxLayout()
        hdr_row.setContentsMargins(0, 0, 0, 0)
        hdr_row.setSpacing(6)
        self._led = LedIndicator("on", accent_hex=self._accent.name(), size=8)
        self._name_lbl = QLabel("DARKI")
        self._name_lbl.setFont(display_font(10, weight=800))
        self._wave_pill = MicWaveformPill(accent_hex=self._accent.name())
        self._wave_pill.setVisible(False)
        self._hint_lbl = QLabel("CLICK CHAT ↗")
        self._hint_lbl.setFont(mono_font(8))
        self._close_btn = QPushButton("×")
        self._close_btn.setFixedSize(20, 20)
        self._close_btn.setToolTip("Dismiss callout")
        self._close_btn.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self._close_btn.clicked.connect(self._dismiss)

        hdr_row.addWidget(self._led)
        hdr_row.addWidget(self._name_lbl)
        hdr_row.addWidget(self._wave_pill)
        hdr_row.addStretch()
        hdr_row.addWidget(self._hint_lbl)
        hdr_row.addWidget(self._close_btn)
        self._root_layout.addLayout(hdr_row)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setFixedWidth(self.BODY_WIDTH)
        self._scroll.setMaximumHeight(self.MAX_SCROLL_H)

        self._text_label = QLabel("")
        self._text_label.setWordWrap(True)
        self._text_label.setTextFormat(Qt.TextFormat.RichText)
        self._text_label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self._text_label.setFont(mono_font(9))
        self._text_label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self._scroll.setWidget(self._text_label)
        self._root_layout.addWidget(self._scroll)

        self._options_row_widget = QWidget()
        self._options_layout = QHBoxLayout(self._options_row_widget)
        self._options_layout.setContentsMargins(0, 2, 0, 0)
        self._options_layout.setSpacing(6)
        self._options_row_widget.setVisible(False)
        self._root_layout.addWidget(self._options_row_widget)
        self._apply_theme_styles()

    def apply_character_theme(self, profile: Dict[str, Any]):
        if not profile:
            return
        self._palette = resolve_theme_palette(profile)
        self._accent = QColor(self._palette["accent"])
        self._accent_secondary = QColor(self._palette["accent_mid"])
        self._bg_color = QColor(self._palette["panel"])
        self._pill_text = self._palette["accent_hi"]

        self._name_lbl.setText(str(profile.get("name", "DARKI")).upper())
        self._wave_pill.set_accent(self._accent.name())
        self._led.set_state("busy" if (self._is_thinking or self._is_listening or self._is_transcribing) else "on", self._accent.name())
        self._apply_theme_styles()
        self.update()

    def _apply_theme_styles(self):
        acc = self._accent.name()
        m_stack = mono_css_stack()
        d_stack = display_css_stack()
        self._name_lbl.setStyleSheet(
            f"color: {acc}; background: transparent; font-family: {d_stack}; font-size: 12px; font-weight: 800; letter-spacing: 1px;"
        )
        self._text_label.setStyleSheet(
            f"color: {self._palette['ink']}; background: transparent; font-family: {m_stack}; font-size: 12px; padding-right: 4px;"
        )
        self._hint_lbl.setStyleSheet(
            f"color: {self._palette['ink_3']}; background: transparent; font-family: {m_stack}; font-size: 10px;"
        )
        self._close_btn.setStyleSheet(
            f"QPushButton {{ background: {self._palette['bg']}; border: 1px solid {self._palette['line_hi']}; color: {self._palette['ink_2']}; font-family: {m_stack}; font-size: 11px; border-radius: 0px; }}"
            f"QPushButton:hover {{ background: {self._palette['danger_bg']}; border-color: {self._palette['danger']}; color: {self._palette['danger']}; }}"
        )
        self._scroll.setStyleSheet(
            f"QScrollArea {{ background: transparent; border: none; }}"
            f"QScrollBar:vertical {{ background: transparent; width: 8px; padding: 2px; }}"
            f"QScrollBar::handle:vertical {{ background: {self._palette['line_hi']}; border-radius: 0px; }}"
            f"QScrollBar::handle:vertical:hover {{ background: {acc}; }}"
            f"QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}"
        )

    def set_tail_side(self, side: str):
        norm = "right" if side == "right" else "left"
        if self._tail_side == norm:
            return
        self._tail_side = norm
        left_m = self.TAIL_LEN + 14 if norm == "left" else 14
        right_m = self.TAIL_LEN + 14 if norm == "right" else 14
        self._root_layout.setContentsMargins(left_m, 10, right_m, 10)
        self.update()

    def set_audio_level(self, rms: float) -> None:
        if self._is_listening:
            self._wave_pill.set_level(rms)

    def show_listening(self, companion_name: Optional[str] = None, hint_text: str = "LISTENING · MOVE CURSOR TO CIRCLE"):
        self._auto_hide_timer.stop()
        self._type_timer.stop()
        self._think_timer.stop()
        self._is_thinking = False
        self._is_transcribing = False
        self._is_listening = True
        self._has_options = False
        self._options_row_widget.setVisible(False)
        if companion_name:
            self._name_lbl.setText(str(companion_name).upper())
        self._led.set_state("busy", self._accent.name())
        self._wave_pill.set_mode("bars")
        self._wave_pill.setVisible(True)
        self._wave_timer.start()
        self._text_label.setText(_escape_html(hint_text))
        self._fit_size()
        self.show()
        self.raise_()

    def show_transcribing(self, companion_name: Optional[str] = None):
        self._auto_hide_timer.stop()
        self._type_timer.stop()
        self._is_listening = False
        self._is_thinking = False
        self._is_transcribing = True
        self._thinking_phase = 0
        self._has_options = False
        self._options_row_widget.setVisible(False)
        if companion_name:
            self._name_lbl.setText(str(companion_name).upper())
        self._led.set_state("busy", self._accent.name())
        self._wave_pill.set_mode("dots")
        self._wave_pill.setVisible(True)
        self._wave_timer.start()
        self._think_timer.start()
        self._text_label.setText("TRANSCRIBING AUDIO...")
        self._fit_size()
        self.show()
        self.raise_()

    def show_thinking(self, companion_name: Optional[str] = None):
        self._auto_hide_timer.stop()
        self._type_timer.stop()
        self._wave_timer.stop()
        self._is_listening = False
        self._is_transcribing = False
        self._is_thinking = True
        self._thinking_phase = 0
        self._has_options = False
        self._options_row_widget.setVisible(False)
        if companion_name:
            self._name_lbl.setText(str(companion_name).upper())
        self._led.set_state("busy", self._accent.name())
        self._wave_pill.set_mode("dots")
        self._wave_pill.setVisible(True)
        self._tick_thinking()
        self._think_timer.start()
        self._fit_size()
        self.show()
        self.raise_()

    def _tick_wave(self):
        if self._is_listening or self._is_transcribing:
            self._wave_pill.tick_idle()
        else:
            self._wave_timer.stop()

    def _tick_thinking(self):
        if not (self._is_thinking or self._is_transcribing):
            self._think_timer.stop()
            return
        dots = "." * ((self._thinking_phase % 3) + 1)
        self._thinking_phase += 1
        label = "TRANSCRIBING" if self._is_transcribing else "ANALYZING"
        self._text_label.setText(f"{label}{dots}")
        self._wave_pill.tick_idle()
        self._fit_size()

    def show_message(self, text: str, options: Optional[List[Dict[str, str]]] = None, is_error: bool = False):
        self._think_timer.stop()
        self._type_timer.stop()
        self._wave_timer.stop()
        self._auto_hide_timer.stop()
        self._is_thinking = False
        self._is_listening = False
        self._is_transcribing = False
        self._wave_pill.setVisible(False)
        self._led.set_state("danger" if is_error else "on", self._accent.name())

        cleaned = _clean_callout_text(text) or "Ready."
        self._full_text = cleaned
        self._visible_chars = 0
        self._flash_tail = 0
        self._populate_options(options or [])

        self._text_label.setText(_escape_html(cleaned))
        self._fit_size()
        self._text_label.setText("▍")
        self.show()
        self.raise_()
        self._type_timer.setInterval(20)
        self._type_timer.start()

    def _populate_options(self, options: List[Dict[str, str]]):
        while self._options_layout.count():
            item = self._options_layout.takeAt(0)
            if w := item.widget():
                w.deleteLater()
        self._has_options = bool(options)
        if not options:
            self._options_row_widget.setVisible(False)
            return

        acc = self._accent.name()
        m_stack = mono_css_stack()
        for opt in options[:4]:
            label = str(opt.get("label") or opt.get("value") or "").strip()
            val = str(opt.get("value") or label).strip()
            if not label:
                continue
            btn = QPushButton(label)
            btn.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            btn.setFont(mono_font(8, bold=True))
            btn.setStyleSheet(
                f"QPushButton {{ background: {self._palette['bg']}; border: 2px solid {self._palette['line_hi']};"
                f" color: {self._pill_text}; border-radius: 0px; font-family: {m_stack}; padding: 3px 8px; }}"
                f"QPushButton:hover {{ background: {acc}; border-color: {acc}; color: {self._palette['accent_ink']}; }}"
            )
            btn.clicked.connect(lambda _=False, v=val: self.option_selected.emit(v))
            self._options_layout.addWidget(btn)
        self._options_layout.addStretch()
        self._options_row_widget.setVisible(True)

    def _render_flashed_text(self, partial: str, flash_count: int) -> str:
        if flash_count <= 0 or len(partial) <= flash_count:
            return f"<span style='color:#ffffff;'>{_escape_html(partial)}</span> ▍"
        settled = partial[:-flash_count]
        fresh = partial[-flash_count:]
        return f"{_escape_html(settled)}<span style='color:#ffffff;'>{_escape_html(fresh)}</span> ▍"

    def _advance_typewriter(self):
        total = len(self._full_text)
        if total == 0:
            self._type_timer.stop()
            return

        step = max(2, min(5, total // 65 + 2))
        prev = self._visible_chars
        self._visible_chars = min(total, self._visible_chars + step)
        newly = self._visible_chars - prev
        partial = self._full_text[: self._visible_chars]

        if self._visible_chars < total:
            self._text_label.setText(self._render_flashed_text(partial, min(6, newly + 2)))
            sb = self._scroll.verticalScrollBar()
            if sb:
                sb.setValue(sb.maximum())
            # Punctuation-aware reveal cadence
            last_ch = partial[-1] if partial else ""
            if last_ch in ".!?":
                self._type_timer.setInterval(190)
            elif last_ch in ",;:":
                self._type_timer.setInterval(80)
            else:
                self._type_timer.setInterval(20)
        else:
            self._text_label.setText(_escape_html(self._full_text))
            self._type_timer.stop()
            if not self._has_options:
                self._auto_hide_timer.start(16000)

    def _fit_size(self):
        text_w = self.BODY_WIDTH - 12
        self._text_label.setFixedWidth(text_w)
        h = self._text_label.heightForWidth(text_w)
        if h <= 0:
            h = self._text_label.sizeHint().height()
        text_h = max(24, min(self.MAX_SCROLL_H, h + 8))
        self._scroll.setFixedHeight(text_h)
        self.adjustSize()

    def _on_auto_hide(self):
        if self.underMouse() or self._is_listening or self._is_thinking or self._is_transcribing or self._type_timer.isActive():
            self._auto_hide_timer.start(4000)
            return
        self.hide()

    def _dismiss(self):
        self._auto_hide_timer.stop()
        self._type_timer.stop()
        self._think_timer.stop()
        self._wave_timer.stop()
        self._is_listening = False
        self._is_thinking = False
        self._is_transcribing = False
        self.hide()
        self.dismissed.emit()

    def enterEvent(self, event):
        self._auto_hide_timer.stop()
        super().enterEvent(event)

    def leaveEvent(self, event):
        if (
            not self._is_listening
            and not self._is_thinking
            and not self._is_transcribing
            and not self._type_timer.isActive()
            and not self._has_options
            and self.isVisible()
        ):
            self._auto_hide_timer.start(10000)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            if self._type_timer.isActive():
                self._type_timer.stop()
                self._visible_chars = len(self._full_text)
                self._text_label.setText(_escape_html(self._full_text))
            else:
                self._dismiss()
                self.expand_requested.emit()
            event.accept()
            return
        super().mousePressEvent(event)

    # --------------------------------------------------------
    # Stepped 20-Vertex Pixel-Frame HUD Painting + 10x6px Pixel Tail
    # --------------------------------------------------------
    def _build_stepped_path(self, x0: float, y0: float, x1: float, y1: float, include_tail: bool) -> QPainterPath:
        s = float(self.STEP)
        tl = float(self.TAIL_LEN)
        mid_y = round((y0 + y1) / 2.0)

        path = QPainterPath()
        path.moveTo(x0 + 2 * s, y0)
        path.lineTo(x1 - 2 * s, y0)
        path.lineTo(x1 - 2 * s, y0 + s)
        path.lineTo(x1 - s, y0 + s)
        path.lineTo(x1 - s, y0 + 2 * s)
        path.lineTo(x1, y0 + 2 * s)

        if include_tail and self._tail_side == "right":
            path.lineTo(x1, mid_y - 6)
            path.lineTo(x1 + 4, mid_y - 6)
            path.lineTo(x1 + 4, mid_y - 3)
            path.lineTo(x1 + tl - 2, mid_y - 3)
            path.lineTo(x1 + tl - 2, mid_y + 3)
            path.lineTo(x1 + 4, mid_y + 3)
            path.lineTo(x1 + 4, mid_y + 6)
            path.lineTo(x1, mid_y + 6)
        path.lineTo(x1, y1 - 2 * s)

        path.lineTo(x1 - s, y1 - 2 * s)
        path.lineTo(x1 - s, y1 - s)
        path.lineTo(x1 - 2 * s, y1 - s)
        path.lineTo(x1 - 2 * s, y1)

        path.lineTo(x0 + 2 * s, y1)
        path.lineTo(x0 + 2 * s, y1 - s)
        path.lineTo(x0 + s, y1 - s)
        path.lineTo(x0 + s, y1 - 2 * s)
        path.lineTo(x0, y1 - 2 * s)

        if include_tail and self._tail_side == "left":
            path.lineTo(x0, mid_y + 6)
            path.lineTo(x0 - 4, mid_y + 6)
            path.lineTo(x0 - 4, mid_y + 3)
            path.lineTo(x0 - tl + 2, mid_y + 3)
            path.lineTo(x0 - tl + 2, mid_y - 3)
            path.lineTo(x0 - 4, mid_y - 3)
            path.lineTo(x0 - 4, mid_y - 6)
            path.lineTo(x0, mid_y - 6)
        path.lineTo(x0, y0 + 2 * s)

        path.lineTo(x0 + s, y0 + 2 * s)
        path.lineTo(x0 + s, y0 + s)
        path.lineTo(x0 + 2 * s, y0 + s)
        path.closeSubpath()
        return path

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)

        pad_l = self.TAIL_LEN + 2 if self._tail_side == "left" else 4
        pad_r = self.TAIL_LEN + 2 if self._tail_side == "right" else 4
        x0 = float(pad_l)
        y0 = 3.0
        x1 = float(self.width() - pad_r)
        y1 = float(self.height() - 4)

        outer = self._build_stepped_path(x0, y0, x1, y1, include_tail=True)

        # Dual-pass outer glow halo
        glow_col = QColor(self._accent)
        glow_col.setAlpha(48)
        painter.setPen(QPen(glow_col, 4.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(outer)

        # Crisp stepped fill + 2px pixel border + 8x8 dot grid
        painter.setPen(QPen(self._accent, 2.0))
        painter.setBrush(QBrush(QColor(self._palette["bg"])))
        painter.drawPath(outer)

        painter.save()
        painter.setClipPath(outer)
        paint_dot_grid(painter, QRect(int(x0), int(y0), max(8, int(x1 - x0)), max(8, int(y1 - y0))))
        painter.restore()
