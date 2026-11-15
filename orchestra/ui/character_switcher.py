"""
OrchestraAI — Stepped Cyber-HUD 1-Click Character Switcher & Personalization
=============================================================================
Instant persona switching across J.A.R.V.I.S., DARKI, and Aiko under the
#051214 CRT-black + #78ffe2 stepped `.px` Cyber-HUD grammar (zero border-radius).
"""

from __future__ import annotations

from typing import Dict, List, Optional
import requests

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .dpi_utils import API_BASE, clamp_to_available_geometry, get_screen_for_point
from .pixel_theme import (
    DEFAULT_PALETTE,
    LedIndicator,
    PixelButton,
    PixelFrame,
    display_font,
    ensure_cyber_fonts_loaded,
    mono_css_stack,
    mono_font,
    resolve_theme_palette,
    stepped_polygon_region,
)
from ..voice.sound_cues import play_ui_cue


class CharacterSelectWorker(QThread):
    finished = pyqtSignal(dict)
    error = pyqtSignal(str)

    def __init__(self, character_id: str):
        super().__init__()
        self.character_id = character_id

    def run(self):
        try:
            resp = requests.post(
                f"{API_BASE}/api/character",
                json={"character_id": self.character_id},
                timeout=5,
            )
            if resp.status_code == 200:
                self.finished.emit(resp.json())
            else:
                self.error.emit(resp.text[:160])
        except Exception as e:
            self.error.emit(str(e))


class CharacterCustomizeDialog(QDialog):
    """Stepped Cyber-HUD modal editor for customizing a character's name, accent, verbosity & voice."""

    ACCENT_PRESETS = [
        ("Cyber Mint", "#78FFE2"),
        ("Arc Cyan", "#38BDF8"),
        ("Neon Orange", "#F97316"),
        ("Sakura Pink", "#F472B6"),
        ("Royal Violet", "#A78BFA"),
        ("Solar Gold", "#FACC15"),
    ]

    EDGE_VOICES = [
        ("British Formal Male (Ryan)", "en-GB-RyanNeural"),
        ("Friendly US Male (Guy)", "en-US-GuyNeural"),
        ("Expressive US Female (Ava)", "en-US-AvaNeural"),
        ("Bright US Female (Jenny)", "en-US-JennyNeural"),
        ("Warm UK Female (Sonia)", "en-GB-SoniaNeural"),
    ]

    def __init__(self, profile: Dict, parent=None):
        super().__init__(parent)
        ensure_cyber_fonts_loaded()
        self.profile = profile
        self.char_id = profile.get("id", "darki")
        self._selected_accent = (profile.get("theme") or {}).get("accent", DEFAULT_PALETTE["accent"])
        self.updated_data: Optional[Dict] = None

        self.setWindowTitle(f"Customize {profile.get('name', 'Companion')}")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Dialog
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMinimumWidth(420)
        self._setup_ui()

    def _setup_ui(self):
        mfont = mono_css_stack()
        self.setStyleSheet(
            f"QLineEdit, QComboBox {{ background: {DEFAULT_PALETTE['bg']};"
            f" border: 2px solid {DEFAULT_PALETTE['line_hi']}; border-radius: 0px;"
            f" color: {DEFAULT_PALETTE['ink']}; padding: 6px 8px; font-family: {mfont}; font-size: 11px; }}"
            f"QLineEdit:focus, QComboBox:focus {{ border-color: {DEFAULT_PALETTE['accent']}; }}"
            f"QComboBox QAbstractItemView {{ background: {DEFAULT_PALETTE['bg']};"
            f" color: {DEFAULT_PALETTE['ink']}; border: 2px solid {DEFAULT_PALETTE['line_hi']}; }}"
        )
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)

        self.shell = PixelFrame(
            self,
            step=2,
            border_w=2,
            fill_hex=DEFAULT_PALETTE["panel"],
            border_hex=DEFAULT_PALETTE["accent"],
            draw_grid=True,
        )
        layout = QVBoxLayout(self.shell)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        hdr = QLabel(f"{self.profile.get('avatar_emoji', '🎭')} CUSTOMIZE {str(self.profile.get('name', '')).upper()}")
        hdr.setFont(display_font(14, 850))
        hdr.setStyleSheet(f"color: {DEFAULT_PALETTE['ink']}; background: transparent;")
        layout.addWidget(hdr)

        for label_txt, attr in (("COMPANION NAME:", "name"), ("RESPONSE DEPTH:", "verbosity"), ("SPOKEN VOICE:", "voice")):
            lbl = QLabel(label_txt)
            lbl.setFont(mono_font(8, bold=True))
            lbl.setStyleSheet(f"color: {DEFAULT_PALETTE['ink_2']}; background: transparent;")
            layout.addWidget(lbl)
            if attr == "name":
                self.name_input = QLineEdit(self.profile.get("name", ""))
                layout.addWidget(self.name_input)
            elif attr == "verbosity":
                self.verbosity_combo = QComboBox()
                for label, key in (
                    ("Concise (1-2 sentences sharp)", "concise"),
                    ("Balanced (Sharp chat, deep tech)", "balanced"),
                    ("Detailed (Thorough breakdowns)", "detailed"),
                ):
                    self.verbosity_combo.addItem(label, key)
                if (idx := self.verbosity_combo.findData(self.profile.get("verbosity", "balanced"))) >= 0:
                    self.verbosity_combo.setCurrentIndex(idx)
                layout.addWidget(self.verbosity_combo)
            else:
                self.voice_combo = QComboBox()
                for label, voice_id in self.EDGE_VOICES:
                    self.voice_combo.addItem(label, voice_id)
                if (v_idx := self.voice_combo.findData(self.profile.get("edge_voice", ""))) >= 0:
                    self.voice_combo.setCurrentIndex(v_idx)
                layout.addWidget(self.voice_combo)

        layout.addLayout(self._build_swatch_row(layout))
        self._refresh_swatches()

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        cancel_btn = PixelButton("Cancel", variant="ghost", step=2)
        cancel_btn.setMinimumWidth(90)
        cancel_btn.clicked.connect(self.reject)
        save_btn = PixelButton("✓ Save", variant="primary", step=2)
        save_btn.setMinimumWidth(120)
        save_btn.clicked.connect(self._on_save)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(save_btn)
        layout.addLayout(btn_row)
        root.addWidget(self.shell)

    def _build_swatch_row(self, layout: QVBoxLayout) -> QHBoxLayout:
        lbl = QLabel("ACCENT TINT:")
        lbl.setFont(mono_font(8, bold=True))
        lbl.setStyleSheet(f"color: {DEFAULT_PALETTE['ink_2']}; background: transparent;")
        layout.addWidget(lbl)
        swatch_row = QHBoxLayout()
        swatch_row.setSpacing(8)
        self._swatch_buttons = []
        for label, hex_col in self.ACCENT_PRESETS:
            btn = QPushButton()
            btn.setFixedSize(26, 26)
            btn.setToolTip(label)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, c=hex_col: self._pick_accent(c))
            swatch_row.addWidget(btn)
            self._swatch_buttons.append((btn, hex_col))
        swatch_row.addStretch()
        return swatch_row

    def _pick_accent(self, hex_col: str):
        play_ui_cue("click")
        self._selected_accent = hex_col
        self._refresh_swatches()

    def _refresh_swatches(self):
        for btn, hex_col in self._swatch_buttons:
            selected = hex_col.lower() == self._selected_accent.lower()
            border = f"3px solid {DEFAULT_PALETTE['ink']}" if selected else f"1px solid {DEFAULT_PALETTE['line_hi']}"
            btn.setStyleSheet(f"background: {hex_col}; border: {border}; border-radius: 0px;")

    def _on_save(self):
        payload = {
            "name": self.name_input.text().strip() or self.profile.get("name"),
            "verbosity": self.verbosity_combo.currentData(),
            "edge_voice": self.voice_combo.currentData(),
            "accent": self._selected_accent,
        }
        try:
            resp = requests.post(
                f"{API_BASE}/api/character/{self.char_id}/customize",
                json=payload,
                timeout=5,
            )
            if resp.status_code == 200:
                play_ui_cue("done")
                self.updated_data = resp.json()
                self.accept()
                return
        except Exception:
            pass
        self.reject()

    def showEvent(self, event):
        super().showEvent(event)
        if self.width() > 10 and self.height() > 10:
            self.setMask(stepped_polygon_region(self.width(), self.height(), step=2))
        if screen := get_screen_for_point(self.geometry().center()):
            geom = screen.availableGeometry()
            pos = self.pos()
            self.move(clamp_to_available_geometry(pos, self.size()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.width() > 10 and self.height() > 10:
            self.setMask(stepped_polygon_region(self.width(), self.height(), step=2))


class CharacterSwitcherPopup(QWidget):
    """Stepped Cyber-HUD 1-click switcher popup displaying J.A.R.V.I.S., DARKI, and Aiko."""

    character_switched = pyqtSignal(dict)
    dismissed = pyqtSignal(bool)  # True = closed by pick/customize; False = clicked outside
    customize_finished = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        ensure_cyber_fonts_loaded()
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Popup
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._characters: List[Dict] = []
        self._active_id: str = "darki"
        self._intentional_close: bool = False
        self._setup_ui()

    def _setup_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)

        self.card = PixelFrame(
            self,
            step=2,
            border_w=2,
            fill_hex=DEFAULT_PALETTE["panel"],
            border_hex=DEFAULT_PALETTE["accent"],
            draw_grid=True,
            glow_center_frac=(0.25, 0.2),
        )
        self.card.setObjectName("SwitcherCard")
        self.card_layout = QVBoxLayout(self.card)
        self.card_layout.setContentsMargins(12, 12, 12, 12)
        self.card_layout.setSpacing(8)

        hdr_row = QHBoxLayout()
        hdr_row.addWidget(LedIndicator("on", accent_hex=DEFAULT_PALETTE["accent"], size=8))
        hdr = QLabel("CHOOSE COMPANION")
        hdr.setFont(display_font(12, 850))
        hdr.setStyleSheet(f"color: {DEFAULT_PALETTE['ink']}; background: transparent;")
        hdr_row.addWidget(hdr, 1)
        self.card_layout.addLayout(hdr_row)

        self.list_container = QVBoxLayout()
        self.list_container.setSpacing(6)
        self.card_layout.addLayout(self.list_container)

        outer.addWidget(self.card)
        self.setFixedWidth(328)

    def _build_character_row(self, prof: Dict, active_id: str) -> PixelFrame:
        cid = prof.get("id", "")
        is_active = cid == active_id
        pal = resolve_theme_palette(prof)
        accent = pal["accent"]

        row_frame = PixelFrame(
            self.card,
            step=2,
            border_w=2,
            fill_hex="#082426" if is_active else DEFAULT_PALETTE["bg"],
            border_hex=accent if is_active else DEFAULT_PALETTE["line_hi"],
        )
        rl = QHBoxLayout(row_frame)
        rl.setContentsMargins(10, 8, 8, 8)
        rl.setSpacing(8)

        rl.addWidget(LedIndicator("on" if is_active else "off", accent_hex=accent, size=8))

        emoji_lbl = QLabel(prof.get("avatar_emoji", "✨"))
        emoji_lbl.setFixedSize(22, 22)
        emoji_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        emoji_lbl.setStyleSheet("font-size: 15px; background: transparent; border: none;")
        rl.addWidget(emoji_lbl)

        text_col = QVBoxLayout()
        text_col.setSpacing(1)
        name_lbl = QLabel(f"{prof.get('name', cid)} · {prof.get('role_badge', '')}")
        name_lbl.setFont(mono_font(8, bold=True))
        name_lbl.setStyleSheet(f"color: {DEFAULT_PALETTE['ink']}; border: none; background: transparent;")
        tag_lbl = QLabel(prof.get("tagline", ""))
        tag_lbl.setWordWrap(True)
        tag_lbl.setFont(mono_font(7))
        tag_lbl.setStyleSheet(f"color: {DEFAULT_PALETTE['ink_3']}; border: none; background: transparent;")
        text_col.addWidget(name_lbl)
        text_col.addWidget(tag_lbl)

        pick_btn = PixelButton("✓ Active" if is_active else "Switch", variant="primary" if is_active else "ghost", step=1)
        pick_btn.setFixedHeight(26)
        pick_btn.setFixedWidth(74)
        pick_btn.clicked.connect(lambda _=False, target_id=cid: self._select_character(target_id))

        gear_btn = PixelButton("⚙", variant="text", step=1)
        gear_btn.setToolTip(f"Customize {prof.get('name', cid)}")
        gear_btn.setFixedSize(26, 26)
        gear_btn.clicked.connect(lambda _=False, p=prof: self._open_customize(p))

        rl.addLayout(text_col, 1)
        rl.addWidget(pick_btn)
        rl.addWidget(gear_btn)
        return row_frame

    def load_and_render(self, characters: List[Dict], active_id: str):
        self._characters = characters
        self._active_id = active_id
        while self.list_container.count():
            if w := self.list_container.takeAt(0).widget():
                w.deleteLater()
        for prof in characters:
            self.list_container.addWidget(self._build_character_row(prof, active_id))
        self.adjustSize()

    def showEvent(self, event):
        super().showEvent(event)
        if self.card.width() > 10 and self.card.height() > 10:
            self.card.setMask(stepped_polygon_region(self.card.width(), self.card.height(), step=2))

    def hideEvent(self, event):
        was_intentional = self._intentional_close
        self._intentional_close = False
        super().hideEvent(event)
        self.dismissed.emit(was_intentional)

    def _select_character(self, character_id: str):
        play_ui_cue("click")
        self._intentional_close = True
        self.hide()
        self._worker = CharacterSelectWorker(character_id)
        self._worker.finished.connect(self.character_switched.emit)
        self._worker.start()

    def _open_customize(self, profile: Dict):
        play_ui_cue("click")
        self._intentional_close = True
        self.hide()
        dlg = CharacterCustomizeDialog(profile, parent=self.parent())
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.updated_data:
            self.character_switched.emit(dlg.updated_data)
        self.customize_finished.emit()
