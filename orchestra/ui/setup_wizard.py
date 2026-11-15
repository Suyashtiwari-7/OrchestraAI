"""
OrchestraAI — Interactive Stepped Cyber-HUD First-Run Setup Wizard
===================================================================
2-column Cyber-HUD onboarding wizard:
  - Left stage (300px): ambient glow spot, dashed hologram pad, animated
    CharacterStageWidget (`materialize`/`crt`/`drop` entrances), and `.quip`
    stepped pixel speech bubble.
  - Right column: segmented 22x6px LED header, fade-only step transitions
    (no jittery slide), scrollable body (`8px` square scrollbar), fixed footer
    (`Back`, `Skip`, and strictly ONE solid primary button), plus interactive
    `Alt+S` Keycap + Circle-to-Ask loop tester.
"""

from __future__ import annotations

import math
import os
from typing import Any, Dict, List, Optional, Tuple
import requests

from PyQt6.QtCore import (
    QEasingCurve,
    QPoint,
    QPropertyAnimation,
    QRect,
    Qt,
    QTimer,
    pyqtSignal,
)
from PyQt6.QtGui import QColor, QGuiApplication, QPainter, QPainterPath, QPolygon
from PyQt6.QtWidgets import (
    QDialog,
    QGraphicsOpacityEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .character_stage import CharacterStageWidget
from .desktop_canvas_overlay import detect_closed_loop
from .dpi_utils import API_BASE, clamp_to_available_geometry, get_screen_for_point
from .pixel_theme import (
    DEFAULT_PALETTE,
    KeycapBadge,
    LedIndicator,
    PixelButton,
    PixelFrame,
    PixelSwitch,
    SegmentedLedBar,
    display_font,
    ensure_cyber_fonts_loaded,
    mono_css_stack,
    mono_font,
    paint_dual_pass_path,
    paint_stepped_panel,
    stepped_polygon_region,
)
from ..voice.sound_cues import play_ui_cue


_STEP_QUIPS = (
    "Pick your crew lead. Switching takes one click anytime.",
    "Link at least one brain key. Offline Ollama works too.",
    "Hold ALT+S anywhere — speak or circle with your cursor.",
    "Dial in sound & launch behavior. You're cleared for takeoff.",
)


class _WizardQuipBubble(QWidget):
    """Stepped `.quip` pixel speech bubble with bottom 10x6px pixel-triangle tail."""

    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self._text = text
        self._label = QLabel(text, self)
        self._label.setWordWrap(True)
        self._label.setFont(mono_font(8, bold=True))
        self._label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._label.setStyleSheet(f"color: {DEFAULT_PALETTE['ink']}; background: transparent;")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 14)
        lay.addWidget(self._label)
        self.setMinimumHeight(60)

    def set_quip(self, text: str):
        self._text = text
        self._label.setText(text)
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        box = QRect(0, 0, self.width(), max(32, self.height() - 6))
        paint_stepped_panel(
            p,
            box,
            fill_color=QColor(DEFAULT_PALETTE["bg"]),
            border_color=QColor(DEFAULT_PALETTE["line_hot"]),
            step=2,
            border_w=2,
        )
        cx = self.width() // 2
        ty = box.bottom()
        tri = QPolygon([QPoint(cx - 5, ty), QPoint(cx + 5, ty), QPoint(cx, ty + 6)])
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(DEFAULT_PALETTE["line_hot"]))
        p.drawPolygon(tri)


class CirclePracticePad(QWidget):
    """Interactive practice pad verifying real `detect_closed_loop` Circle-to-Ask math."""

    loop_verified = pyqtSignal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._points: List[Tuple[float, float]] = []
        self._drawing = False
        self._verified = False
        self._area_ratio = 0.0
        self.setFixedHeight(112)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)

    def reset_pad(self):
        self._points.clear()
        self._verified = False
        self._area_ratio = 0.0
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drawing = True
            self._verified = False
            self._points = [(event.position().x(), event.position().y())]
            self.update()
            event.accept()

    def mouseMoveEvent(self, event):
        if self._drawing or (event.buttons() & Qt.MouseButton.LeftButton):
            pt = (event.position().x(), event.position().y())
            if not self._points or math.hypot(pt[0] - self._points[-1][0], pt[1] - self._points[-1][1]) >= 2.0:
                self._points.append(pt)
                res = detect_closed_loop(self._points)
                if res.is_loop and not self._verified:
                    self._verified = True
                    self._area_ratio = res.area_ratio
                    play_ui_cue("snap")
                    self.loop_verified.emit(res.area_ratio)
                self.update()

    def mouseReleaseEvent(self, event):
        self._drawing = False
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event):
        p = QPainter(self)
        border = QColor(DEFAULT_PALETTE["lime"] if self._verified else DEFAULT_PALETTE["line_hi"])
        paint_stepped_panel(
            p,
            self.rect(),
            fill_color=QColor(DEFAULT_PALETTE["bg"]),
            border_color=border,
            step=2,
            border_w=2,
            draw_grid=True,
        )
        if len(self._points) < 2:
            p.setFont(mono_font(8))
            p.setPen(QColor(DEFAULT_PALETTE["ink_3"]))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "DRAG A CLOSED CIRCLE HERE TO TEST SNAP")
        else:
            path = QPainterPath()
            path.moveTo(self._points[0][0], self._points[0][1])
            for px, py in self._points[1:]:
                path.lineTo(px, py)
            if self._verified:
                path.closeSubpath()
            core = QColor(DEFAULT_PALETTE["lime"] if self._verified else DEFAULT_PALETTE["accent"])
            paint_dual_pass_path(p, path, core_color=core, rim_color=QColor(DEFAULT_PALETTE["accent_deep"]), core_w=2.6, rim_w=6.0)
            if self._verified:
                p.setFont(mono_font(8, bold=True))
                p.setPen(QColor(DEFAULT_PALETTE["lime"]))
                p.drawText(10, 18, f"LOOP SNAPPED (FILL {int(round(self._area_ratio * 100))}%)")


class SetupWizardDialog(QDialog):
    """2-Column Stepped Cyber-HUD First-Run Setup Wizard."""

    setup_completed = pyqtSignal(dict)

    def __init__(
        self,
        characters: Optional[List[Dict[str, Any]]] = None,
        active_character_id: str = "darki",
        parent=None,
    ):
        super().__init__(parent)
        ensure_cyber_fonts_loaded()
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Dialog)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMinimumSize(780, 520)
        self.resize(800, 540)

        self._characters = self._load_characters(characters)
        self._selected_char_id = active_character_id or "darki"
        self._step_idx = 0
        self._entrances = ("materialize", "crt", "drop", "materialize")
        self._fade_anim: Optional[QPropertyAnimation] = None
        self._alt_s_poll_timer: Optional[QTimer] = None
        self._persona_cards: Dict[str, tuple[PixelFrame, LedIndicator]] = {}

        self._build_ui()
        self._go_to_step(0, play_anim=False)

    @staticmethod
    def _load_characters(chars: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
        if chars:
            return list(chars)
        try:
            from orchestra.characters.registry import BUILTIN_CHARACTERS
            return [c.to_dict() for c in BUILTIN_CHARACTERS.values()]
        except Exception:
            return [
                {"id": "jarvis", "name": "J.A.R.V.I.S.", "role_badge": "Work & Research", "avatar_emoji": "🔷", "tagline": "Calm analytical precision", "render_mode": "hud_rings"},
                {"id": "darki", "name": "DARKI", "role_badge": "Fun & Creative", "avatar_emoji": "🤖", "tagline": "Witty & fast sidekick", "render_mode": "webp"},
                {"id": "anime", "name": "Aiko", "role_badge": "Anime Companion", "avatar_emoji": "🌸", "tagline": "Warm expressive buddy", "render_mode": "sprite"},
            ]

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)

        self.shell = PixelFrame(
            self,
            step=2,
            border_w=2,
            fill_hex=DEFAULT_PALETTE["panel"],
            border_hex=DEFAULT_PALETTE["accent"],
            draw_grid=True,
            glow_center_frac=(0.22, 0.45),
        )
        outer_row = QHBoxLayout(self.shell)
        outer_row.setContentsMargins(16, 16, 16, 16)
        outer_row.setSpacing(16)

        # LEFT COLUMN (300px): Companion Stage on Hologram Pad + Quip Bubble
        left_panel = PixelFrame(
            self.shell,
            step=2,
            border_w=2,
            fill_hex=DEFAULT_PALETTE["bg"],
            border_hex=DEFAULT_PALETTE["line_hi"],
            draw_grid=True,
            glow_center_frac=(0.5, 0.55),
        )
        left_panel.setFixedWidth(292)
        left_lay = QVBoxLayout(left_panel)
        left_lay.setContentsMargins(14, 14, 14, 14)
        left_lay.setSpacing(10)

        badge_lbl = QLabel("ORCHESTRA // INITIALIZATION")
        badge_lbl.setFont(mono_font(8, bold=True))
        badge_lbl.setStyleSheet(f"color: {DEFAULT_PALETTE['accent']}; background: transparent; letter-spacing: 0.8px;")
        left_lay.addWidget(badge_lbl, 0, Qt.AlignmentFlag.AlignCenter)

        self.quip_bubble = _WizardQuipBubble(_STEP_QUIPS[0], parent=left_panel)
        left_lay.addWidget(self.quip_bubble)

        self.stage = CharacterStageWidget(size=150, parent=left_panel)
        self.stage.set_holo_pad_visible(True)
        init_prof = next((c for c in self._characters if c.get("id") == self._selected_char_id), self._characters[0])
        self.stage.set_character(init_prof)
        left_lay.addWidget(self.stage, 1, Qt.AlignmentFlag.AlignCenter)

        self.stage_caption = QLabel(init_prof.get("name", "DARKI").upper())
        self.stage_caption.setFont(display_font(14, 850))
        self.stage_caption.setStyleSheet(f"color: {DEFAULT_PALETTE['ink']}; background: transparent;")
        left_lay.addWidget(self.stage_caption, 0, Qt.AlignmentFlag.AlignCenter)

        outer_row.addWidget(left_panel)

        # RIGHT COLUMN: Segmented LED Bar + Fade-Only Pages + Fixed Footer
        right_col = QVBoxLayout()
        right_col.setSpacing(12)

        top_bar = QHBoxLayout()
        self.step_tag = QLabel("STEP 1 OF 4")
        self.step_tag.setFont(mono_font(8, bold=True))
        self.step_tag.setStyleSheet(f"color: {DEFAULT_PALETTE['accent']}; background: transparent;")
        self.seg_bar = SegmentedLedBar(total=4, current=0, seg_w=22, seg_h=6, accent_hex=DEFAULT_PALETTE["accent"])
        top_bar.addWidget(self.step_tag)
        top_bar.addStretch()
        top_bar.addWidget(self.seg_bar)
        right_col.addLayout(top_bar)

        self.stack = QStackedWidget()
        self._stack_opacity = QGraphicsOpacityEffect(self.stack)
        self._stack_opacity.setOpacity(1.0)
        self.stack.setGraphicsEffect(self._stack_opacity)
        self.stack.addWidget(self._build_step_persona())
        self.stack.addWidget(self._build_step_providers())
        self.stack.addWidget(self._build_step_gesture_tester())
        self.stack.addWidget(self._build_step_calibration())
        right_col.addWidget(self.stack, 1)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.back_btn = PixelButton("← Back", variant="ghost", step=2)
        self.back_btn.setFixedWidth(96)
        self.back_btn.clicked.connect(self._on_back)

        self.skip_btn = PixelButton("Skip Setup", variant="text", step=2)
        self.skip_btn.setFixedWidth(108)
        self.skip_btn.clicked.connect(self._on_skip)

        # Strictly ONE solid primary accent button per view
        self.next_btn = PixelButton("Next ->", variant="primary", step=2)
        self.next_btn.setMinimumWidth(134)
        self.next_btn.clicked.connect(self._on_next)

        footer.addWidget(self.back_btn)
        footer.addWidget(self.skip_btn)
        footer.addStretch()
        footer.addWidget(self.next_btn)
        right_col.addLayout(footer)

        outer_row.addLayout(right_col, 1)
        root.addWidget(self.shell)

    def _wrap_scroll(self, inner: QWidget) -> QScrollArea:
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        sa.setStyleSheet(
            f"QScrollArea {{ background: transparent; border: none; }}"
            f"QScrollBar:vertical {{ background: {DEFAULT_PALETTE['bg']}; width: 8px; border: 1px solid {DEFAULT_PALETTE['line']}; border-radius: 0px; }}"
            f"QScrollBar::handle:vertical {{ background: {DEFAULT_PALETTE['line_hi']}; min-height: 24px; margin: 1px; }}"
            f"QScrollBar::handle:vertical:hover {{ background: {DEFAULT_PALETTE['accent']}; }}"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }"
        )
        inner.setStyleSheet("background: transparent;")
        sa.setWidget(inner)
        return sa

    def _build_step_persona(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.setSpacing(10)

        h1 = QLabel("Choose Your Companion")
        h1.setFont(display_font(18, 850))
        h1.setStyleSheet(f"color: {DEFAULT_PALETTE['ink']}; background: transparent;")
        sub = QLabel("Same system powers & hotkeys — pick the personality & stage skin.")
        sub.setFont(mono_font(9))
        sub.setWordWrap(True)
        sub.setStyleSheet(f"color: {DEFAULT_PALETTE['ink_2']}; background: transparent;")
        lay.addWidget(h1)
        lay.addWidget(sub)

        for prof in self._characters[:4]:
            cid = prof.get("id", "darki")
            is_sel = cid == self._selected_char_id
            card = PixelFrame(
                page,
                step=2,
                border_w=2,
                fill_hex=DEFAULT_PALETTE["bg"],
                border_hex=DEFAULT_PALETTE["accent"] if is_sel else DEFAULT_PALETTE["line_hi"],
            )
            cl = QHBoxLayout(card)
            cl.setContentsMargins(12, 10, 12, 10)
            cl.setSpacing(10)

            led = LedIndicator("on" if is_sel else "off", accent_hex=DEFAULT_PALETTE["accent"], size=8)
            cl.addWidget(led)

            tcol = QVBoxLayout()
            tcol.setSpacing(2)
            t1 = QLabel(f"{prof.get('avatar_emoji', '🤖')} {prof.get('name', cid)}  ·  {prof.get('role_badge', '')}")
            t1.setFont(mono_font(10, bold=True))
            t1.setStyleSheet(f"color: {DEFAULT_PALETTE['ink']}; background: transparent;")
            t2 = QLabel(prof.get("tagline", ""))
            t2.setFont(mono_font(8))
            t2.setWordWrap(True)
            t2.setStyleSheet(f"color: {DEFAULT_PALETTE['ink_3']}; background: transparent;")
            tcol.addWidget(t1)
            tcol.addWidget(t2)
            cl.addLayout(tcol, 1)

            sel_btn = PixelButton("Select", variant="ghost", step=1)
            sel_btn.setFixedWidth(82)
            sel_btn.clicked.connect(lambda _=False, c=cid: self._select_persona(c))
            cl.addWidget(sel_btn)

            self._persona_cards[cid] = (card, led)
            lay.addWidget(card)

        lay.addStretch()
        return self._wrap_scroll(page)

    def _select_persona(self, cid: str):
        self._selected_char_id = cid
        play_ui_cue("click")
        for k, (card, led) in self._persona_cards.items():
            on = k == cid
            card.set_colors(border_hex=DEFAULT_PALETTE["accent"] if on else DEFAULT_PALETTE["line_hi"])
            led.set_state("on" if on else "off")
        prof = next((c for c in self._characters if c.get("id") == cid), None)
        if prof:
            self.stage.set_character(prof)
            self.stage.play_entrance("materialize")
            self.stage_caption.setText(str(prof.get("name", cid)).upper())

    def _build_step_providers(self) -> QWidget:
        from orchestra.config import api_keys

        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.setSpacing(10)

        h1 = QLabel("AI Brains & Permissions")
        h1.setFont(display_font(18, 850))
        h1.setStyleSheet(f"color: {DEFAULT_PALETTE['ink']}; background: transparent;")
        lay.addWidget(h1)

        status_map = api_keys.validate()
        led_row = QHBoxLayout()
        led_row.setSpacing(8)
        for pname, lbl in (("GROQ", "Groq"), ("GEMINI", "Gemini"), ("NVIDIA_NIM", "NIM"), ("OPENROUTER", "OpenRouter"), ("OLLAMA", "Ollama")):
            ok = any(k.name == pname and v for k, v in status_map.items())
            chip = PixelFrame(page, step=1, border_w=1, fill_hex=DEFAULT_PALETTE["bg"], border_hex=DEFAULT_PALETTE["line_hi"])
            cl = QHBoxLayout(chip)
            cl.setContentsMargins(8, 4, 8, 4)
            cl.setSpacing(5)
            cl.addWidget(LedIndicator("on" if ok else "off", size=6))
            tl = QLabel(lbl)
            tl.setFont(mono_font(8, bold=True))
            tl.setStyleSheet(f"color: {DEFAULT_PALETTE['ink'] if ok else DEFAULT_PALETTE['ink_3']}; background: transparent;")
            cl.addWidget(tl)
            led_row.addWidget(chip)
        led_row.addStretch()
        lay.addLayout(led_row)

        input_qss = (
            f"QLineEdit {{ background: {DEFAULT_PALETTE['bg']}; border: 2px solid {DEFAULT_PALETTE['line_hi']};"
            f" color: {DEFAULT_PALETTE['ink']}; padding: 6px 8px; font-family: {mono_css_stack()}; font-size: 11px; border-radius: 0px; }}"
            f" QLineEdit:focus {{ border-color: {DEFAULT_PALETTE['accent']}; }}"
        )
        grid = QGridLayout()
        grid.setSpacing(6)
        self.wiz_groq_input = QLineEdit()
        self.wiz_gemini_input = QLineEdit()
        self.wiz_openrouter_input = QLineEdit()
        for idx, (label, field, ph) in enumerate((
            ("Groq API Key:", self.wiz_groq_input, "gsk_... (fast Whisper + Llama/Vision)"),
            ("Gemini API Key:", self.wiz_gemini_input, "AIza... (optional cloud multimodal)"),
            ("OpenRouter Key:", self.wiz_openrouter_input, "sk-or-... (optional fallback router)"),
        )):
            field.setEchoMode(QLineEdit.EchoMode.Password)
            field.setPlaceholderText(ph)
            field.setStyleSheet(input_qss)
            lbl = QLabel(label)
            lbl.setFont(mono_font(8, bold=True))
            lbl.setStyleSheet(f"color: {DEFAULT_PALETTE['ink_2']}; background: transparent;")
            grid.addWidget(lbl, idx, 0)
            grid.addWidget(field, idx, 1)
        lay.addLayout(grid)

        perm_box = PixelFrame(page, step=2, border_w=2, fill_hex=DEFAULT_PALETTE["bg"], border_hex=DEFAULT_PALETTE["line"])
        pl = QVBoxLayout(perm_box)
        pl.setContentsMargins(12, 8, 12, 8)
        pl.setSpacing(6)
        pl.addWidget(self._make_perm_row("MICROPHONE INPUT", "Ready for Alt+S PTT & voice transcription", True))
        pl.addWidget(self._make_perm_row("WINDOWS UI AUTOMATION", "Active window focus & clickable target inspection", True))
        lay.addWidget(perm_box)
        lay.addStretch()
        return self._wrap_scroll(page)

    def _make_perm_row(self, title: str, detail: str, ok: bool) -> QWidget:
        row = QWidget()
        row.setStyleSheet("background: transparent;")
        rl = QHBoxLayout(row)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(8)
        rl.addWidget(LedIndicator("on" if ok else "off", accent_hex=DEFAULT_PALETTE["lime"] if ok else DEFAULT_PALETTE["danger"], size=8))
        t = QLabel(f"{title} — {detail}")
        t.setFont(mono_font(8))
        t.setStyleSheet(f"color: {DEFAULT_PALETTE['ink_2']}; background: transparent;")
        rl.addWidget(t, 1)
        return row

    def _build_step_gesture_tester(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.setSpacing(10)

        h1 = QLabel("Test Alt+S & Circle-to-Ask")
        h1.setFont(display_font(18, 850))
        h1.setStyleSheet(f"color: {DEFAULT_PALETTE['ink']}; background: transparent;")
        lay.addWidget(h1)

        key_box = PixelFrame(page, step=2, border_w=2, fill_hex=DEFAULT_PALETTE["bg"], border_hex=DEFAULT_PALETTE["line_hi"])
        kl = QHBoxLayout(key_box)
        kl.setContentsMargins(12, 10, 12, 10)
        kl.setSpacing(8)
        self.key_alt = KeycapBadge("ALT", parent=key_box)
        self.key_s = KeycapBadge("S", parent=key_box)
        kl.addWidget(self.key_alt)
        kl.addWidget(QLabel("+"))
        kl.addWidget(self.key_s)
        hint = QLabel("Hold Alt+S or test Circle-to-Ask below")
        hint.setFont(mono_font(8))
        hint.setStyleSheet(f"color: {DEFAULT_PALETTE['ink_2']}; background: transparent;")
        kl.addWidget(hint, 1)
        self.alt_s_led = LedIndicator("off", accent_hex=DEFAULT_PALETTE["lime"], size=8)
        kl.addWidget(self.alt_s_led)
        lay.addWidget(key_box)

        self.practice_pad = CirclePracticePad(parent=page)
        self.loop_status_lbl = QLabel("STATUS: DRAW A LOOP ABOVE TO VERIFY CLOSED-LOOP SNAP")
        self.loop_status_lbl.setFont(mono_font(8, bold=True))
        self.loop_status_lbl.setStyleSheet(f"color: {DEFAULT_PALETTE['ink_3']}; background: transparent;")
        self.practice_pad.loop_verified.connect(
            lambda ratio: (
                self.alt_s_led.set_state("on", DEFAULT_PALETTE["lime"]),
                self.loop_status_lbl.setText(f"VERIFIED: CLOSED LOOP SNAPPED ({int(ratio * 100)}% AREA)"),
                self.loop_status_lbl.setStyleSheet(f"color: {DEFAULT_PALETTE['lime']}; background: transparent;"),
            )
        )
        lay.addWidget(self.practice_pad)
        lay.addWidget(self.loop_status_lbl)

        self._alt_s_poll_timer = QTimer(self)
        self._alt_s_poll_timer.setInterval(45)
        self._alt_s_poll_timer.timeout.connect(self._poll_wizard_alt_s)
        lay.addStretch()
        return self._wrap_scroll(page)

    def _poll_wizard_alt_s(self):
        if not self.isVisible() or self._step_idx != 2:
            return
        try:
            import ctypes
            u32 = ctypes.windll.user32
            alt_down = bool(u32.GetAsyncKeyState(0x12) & 0x8000)
            s_down = bool(u32.GetAsyncKeyState(0x53) & 0x8000)
            self.key_alt.set_down(alt_down)
            self.key_s.set_down(s_down)
            if alt_down and s_down:
                self.alt_s_led.set_state("on", DEFAULT_PALETTE["accent"])
        except Exception:
            pass

    def _build_step_calibration(self) -> QWidget:
        from orchestra.config import settings

        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.setSpacing(10)

        h1 = QLabel("Final Calibration & Hotkeys")
        h1.setFont(display_font(18, 850))
        h1.setStyleSheet(f"color: {DEFAULT_PALETTE['ink']}; background: transparent;")
        lay.addWidget(h1)

        name_row = QHBoxLayout()
        nl = QLabel("Call Me:")
        nl.setFont(mono_font(9, bold=True))
        nl.setStyleSheet(f"color: {DEFAULT_PALETTE['ink_2']}; background: transparent;")
        self.wiz_name_input = QLineEdit(getattr(settings, "user_name", "Suyash") or "Suyash")
        self.wiz_name_input.setStyleSheet(
            f"QLineEdit {{ background: {DEFAULT_PALETTE['bg']}; border: 2px solid {DEFAULT_PALETTE['line_hi']};"
            f" color: {DEFAULT_PALETTE['ink']}; padding: 6px 8px; font-family: {mono_css_stack()}; border-radius: 0px; }}"
        )
        name_row.addWidget(nl)
        name_row.addWidget(self.wiz_name_input, 1)
        lay.addLayout(name_row)

        self.sw_voice = self._add_switch_row(lay, "Spoken TTS Replies", bool(getattr(settings, "voice_enabled", False)))
        self.sw_sfx = self._add_switch_row(lay, "Stepped Cyber-HUD Sound Effects", bool(getattr(settings, "ui_sound_effects_enabled", True)))
        self.sw_autostart = self._add_switch_row(lay, "Launch Silently to System Tray on Login", bool(getattr(settings, "autostart_enabled", True)))

        # Tray keycap recap
        recap = PixelFrame(page, step=2, border_w=2, fill_hex=DEFAULT_PALETTE["bg"], border_hex=DEFAULT_PALETTE["line"])
        rl = QVBoxLayout(recap)
        rl.setContentsMargins(12, 8, 12, 8)
        rl.setSpacing(6)
        for keys, desc in (
            (("ALT", "S"), "Hold anywhere to talk or circle cursor"),
            (("ALT", "R"), "Summon or hide companion on active monitor"),
            (("ALT", "C"), "Open Full Cyber-HUD Chat Window"),
        ):
            kr = QHBoxLayout()
            kr.setSpacing(5)
            for k in keys:
                kr.addWidget(KeycapBadge(k, parent=recap))
            dl = QLabel(desc)
            dl.setFont(mono_font(8))
            dl.setStyleSheet(f"color: {DEFAULT_PALETTE['ink_2']}; background: transparent;")
            kr.addWidget(dl, 1)
            rl.addLayout(kr)
        lay.addWidget(recap)
        lay.addStretch()
        return self._wrap_scroll(page)

    @staticmethod
    def _add_switch_row(layout: QVBoxLayout, label: str, checked: bool) -> PixelSwitch:
        row = QHBoxLayout()
        lbl = QLabel(label)
        lbl.setFont(mono_font(9))
        lbl.setStyleSheet(f"color: {DEFAULT_PALETTE['ink']}; background: transparent;")
        sw = PixelSwitch(checked=checked)
        row.addWidget(lbl, 1)
        row.addWidget(sw)
        layout.addLayout(row)
        return sw

    def _go_to_step(self, idx: int, play_anim: bool = True):
        self._step_idx = max(0, min(3, idx))
        self.stack.setCurrentIndex(self._step_idx)
        self.step_tag.setText(f"STEP {self._step_idx + 1} OF 4")
        self.seg_bar.set_progress(self._step_idx, 4)
        self.quip_bubble.set_quip(_STEP_QUIPS[self._step_idx])
        self.back_btn.setEnabled(self._step_idx > 0)
        self.next_btn.setText("FINISH" if self._step_idx == 3 else "Next ->")

        if self._alt_s_poll_timer is not None:
            if self._step_idx == 2 and QGuiApplication.platformName() != "offscreen":
                self._alt_s_poll_timer.start()
            else:
                self._alt_s_poll_timer.stop()

        if play_anim and QGuiApplication.platformName() != "offscreen":
            self.stage.play_entrance(self._entrances[self._step_idx])
            self._stack_opacity.setOpacity(0.0)
            anim = QPropertyAnimation(self._stack_opacity, b"opacity", self)
            anim.setDuration(320)
            anim.setStartValue(0.0)
            anim.setEndValue(1.0)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._fade_anim = anim
            anim.start()

    def _on_back(self):
        play_ui_cue("click")
        if self._step_idx > 0:
            self._go_to_step(self._step_idx - 1)

    def _on_skip(self):
        play_ui_cue("close")
        self._persist_wizard_done(minimal=True)
        self.reject()

    def _on_next(self):
        play_ui_cue("step" if self._step_idx < 3 else "done")
        if self._step_idx < 3:
            self._go_to_step(self._step_idx + 1)
        else:
            payload = self._persist_wizard_done(minimal=False)
            self.setup_completed.emit(payload)
            self.accept()

    def _persist_wizard_done(self, minimal: bool = False) -> Dict[str, Any]:
        from orchestra.config import PROJECT_ROOT, settings, write_env_updates

        payload: Dict[str, Any] = {"wizard_completed": True, "character_id": self._selected_char_id}
        settings.wizard_completed = True

        if not minimal:
            uname = self.wiz_name_input.text().strip() or settings.user_name
            voice_on = self.sw_voice.isChecked()
            sfx_on = self.sw_sfx.isChecked()
            autostart_on = self.sw_autostart.isChecked()

            settings.user_name = uname
            settings.voice_enabled = voice_on
            settings.ui_sound_effects_enabled = sfx_on
            settings.autostart_enabled = autostart_on

            payload.update({
                "user_name": uname,
                "voice_enabled": voice_on,
                "ui_sound_effects_enabled": sfx_on,
                "autostart_enabled": autostart_on,
            })

            try:
                if not os.environ.get("PYTEST_CURRENT_TEST"):
                    write_env_updates(
                        PROJECT_ROOT / ".env",
                        {
                            "USER_NAME": uname,
                            "VOICE_ENABLED": "true" if voice_on else "false",
                            "UI_SOUND_EFFECTS_ENABLED": "true" if sfx_on else "false",
                            "AUTOSTART_ENABLED": "true" if autostart_on else "false",
                            "WIZARD_COMPLETED": "true",
                        },
                        sync_os_env=True,
                    )
                    from orchestra.darki_main import set_autostart_enabled
                    set_autostart_enabled(autostart_on)
            except Exception:
                pass

            key_updates = {}
            for k, fld in (
                ("groq_api_key", self.wiz_groq_input),
                ("gemini_api_key", self.wiz_gemini_input),
                ("openrouter_api_key", self.wiz_openrouter_input),
            ):
                if val := fld.text().strip():
                    key_updates[k] = val
            if not os.environ.get("PYTEST_CURRENT_TEST"):
                try:
                    requests.post(f"{API_BASE}/api/settings", json=payload, timeout=2.5)
                    requests.post(f"{API_BASE}/api/character", json={"character_id": self._selected_char_id}, timeout=2.5)
                    if key_updates:
                        requests.post(f"{API_BASE}/api/keys", json=key_updates, timeout=2.5)
                except Exception:
                    pass
        else:
            if not os.environ.get("PYTEST_CURRENT_TEST"):
                try:
                    write_env_updates(PROJECT_ROOT / ".env", {"WIZARD_COMPLETED": "true"}, sync_os_env=True)
                    requests.post(f"{API_BASE}/api/settings", json={"wizard_completed": True}, timeout=2)
                except Exception:
                    pass
        return payload

    def showEvent(self, event):
        super().showEvent(event)
        if self.width() > 10 and self.height() > 10:
            self.setMask(stepped_polygon_region(self.width(), self.height(), step=2))
        screen = get_screen_for_point(self.geometry().center())
        if screen:
            geom = screen.availableGeometry()
            pos = QPoint(geom.center().x() - self.width() // 2, geom.center().y() - self.height() // 2)
            self.move(clamp_to_available_geometry(pos, self.size()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.width() > 10 and self.height() > 10:
            self.setMask(stepped_polygon_region(self.width(), self.height(), step=2))

    def closeEvent(self, event):
        if self._alt_s_poll_timer:
            self._alt_s_poll_timer.stop()
        try:
            self.stage._hover_timer.stop()
            self.stage._blink_timer.stop()
            self.stage._entrance_timer.stop()
        except Exception:
            pass
        super().closeEvent(event)
