"""
OrchestraAI — Stepped Cyber-HUD Action Review, Settings & App Fallback Dialogs
==============================================================================
Unified CRT-black (#051214) & phosphor mint (#78ffe2) stepped `.px` dialogs
dynamically aware of the active companion (J.A.R.V.I.S., DARKI, or Aiko).
"""

from __future__ import annotations

import os
from typing import Dict, List, Optional
import requests

from PyQt6.QtCore import QEasingCurve, QPoint, QPropertyAnimation, Qt, QThread, pyqtSignal
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QGraphicsOpacityEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .dpi_utils import API_BASE, clamp_to_available_geometry, get_screen_for_point
from .pixel_theme import (
    DEFAULT_PALETTE,
    InlineConfirmButton,
    LedIndicator,
    PixelButton,
    PixelFrame,
    PixelSwitch,
    crt_beam_open,
    display_font,
    ensure_cyber_fonts_loaded,
    mono_css_stack,
    mono_font,
    resolve_theme_palette,
    stepped_polygon_region,
)
from ..voice.sound_cues import play_ui_cue

try:
    from qfluentwidgets import (
        Pivot,
        SegmentedWidget,
        PrimaryPushButton,
        PushButton,
        setTheme,
        Theme,
        setThemeColor,
        FluentIcon,
    )
    _HAS_FLUENT = True
except ImportError:
    _HAS_FLUENT = False


def _cyber_input_qss(accent: str) -> str:
    mfont = mono_css_stack()
    return (
        f"QLineEdit, QComboBox {{ background: #141722;"
        f" border: 1px solid rgba(255, 255, 255, 0.10); border-radius: 6px;"
        f" color: #F4F4F6; padding: 6px 10px;"
        f" font-family: {mfont}; font-size: 11px; }}"
        f"QLineEdit:focus, QComboBox:focus {{ border-color: {accent}; }}"
        f"QComboBox::drop-down {{ border: none; width: 22px; background: transparent; }}"
        f"QComboBox QAbstractItemView {{ background: #0E1017;"
        f" color: #F4F4F6; border: 1px solid rgba(255, 255, 255, 0.10);"
        f" selection-background-color: rgba(255, 91, 0, 0.35);"
        f" selection-color: #FFFFFF; border-radius: 6px; }}"
    )


def _text_edit_qss(editable: bool, accent: str = DEFAULT_PALETTE["accent"]) -> str:
    mfont = mono_css_stack()
    bg = "#082224" if editable else DEFAULT_PALETTE["bg"]
    border = accent if editable else DEFAULT_PALETTE["line_hi"]
    return (
        f"QTextEdit {{ background: {bg}; border: 2px solid {border}; border-radius: 0px;"
        f" color: {DEFAULT_PALETTE['ink']}; font-family: {mfont}; font-size: 11px; padding: 10px; }}"
    )


_HEADER_PARSERS = {
    "to:": ("to", False),
    "subject:": ("subject", False),
    "date:": ("date", False),
    "time:": ("time", False),
    "message:": ("message", False),
    "duration:": ("duration", True),
}


def parse_edited_fields(text: str) -> dict:
    """Parses key-value headers and body/message from edited text."""
    fields: dict = {}
    body_lines: list[str] = []
    parsing_body = False

    for line in text.split("\n"):
        if parsing_body:
            body_lines.append(line)
            continue

        stripped = line.strip()
        if not stripped:
            parsing_body = True
            continue

        lower_line = stripped.lower()
        matched_header = False
        for prefix, (key, is_dur) in _HEADER_PARSERS.items():
            if lower_line.startswith(prefix):
                val = stripped[len(prefix):].strip()
                if is_dur:
                    dur_str = val.replace("minutes", "").replace("mins", "").replace("minute", "").strip()
                    fields[key] = int(dur_str) if dur_str.isdigit() else 60
                else:
                    fields[key] = val
                matched_header = True
                break
        if matched_header:
            continue

        parsing_body = True
        if lower_line.startswith("code:"):
            body_lines.append(stripped[5:].strip())
        elif lower_line.startswith("command:"):
            body_lines.append(stripped[8:].strip())
        else:
            body_lines.append(line)

    fields["body"] = "\n".join(body_lines).strip()
    return fields


class _SteppedDragDialog(QDialog):
    """Frameless stepped `.px` dialog base with top-bar drag and screen capture exclusion."""

    def __init__(self, accent_hex: str = DEFAULT_PALETTE["accent"], parent=None):
        super().__init__(parent)
        ensure_cyber_fonts_loaded()
        self._hud_accent = accent_hex or DEFAULT_PALETTE["accent"]
        self._drag_pos: Optional[QPoint] = None
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Dialog
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() <= 46:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_pos is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_pos = None
        super().mouseReleaseEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        if self.width() > 10 and self.height() > 10:
            self.setMask(stepped_polygon_region(self.width(), self.height(), step=2))
        anchor = self.parentWidget().geometry().center() if self.parentWidget() else self.geometry().center()
        if screen := get_screen_for_point(anchor):
            geom = screen.availableGeometry()
            pos = QPoint(geom.center().x() - self.width() // 2, geom.center().y() - self.height() // 2)
            self.move(clamp_to_available_geometry(pos, self.size()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.width() > 10 and self.height() > 10:
            self.setMask(stepped_polygon_region(self.width(), self.height(), step=2))


class WingetInstallWorker(QThread):
    finished = pyqtSignal(bool, str)

    def __init__(self, app_id: str):
        super().__init__()
        self.app_id = app_id

    def run(self):
        try:
            resp = requests.post(
                f"{API_BASE}/api/system/install_app",
                json={"app_id": self.app_id},
                timeout=190,
            )
            if resp.status_code == 200:
                try:
                    data = resp.json()
                except Exception:
                    data = {}
                if isinstance(data, dict) and "success" in data and not data["success"]:
                    err = data.get("error") or data.get("details") or "Installation failed."
                    self.finished.emit(False, str(err))
                else:
                    msg = (data.get("details") if isinstance(data, dict) else None) or "Installation complete."
                    self.finished.emit(True, str(msg))
            else:
                self.finished.emit(False, f"Failed with status code: {resp.status_code}")
        except Exception as e:
            self.finished.emit(False, str(e))


class AppFallbackWizard(_SteppedDragDialog):
    """Interactive multi-step Cyber-HUD questionnaire dialog for missing applications."""

    CHOICE_INSTALL = "install"
    CHOICE_ALTERNATIVE = "alternative"
    CHOICE_STORE = "store"
    CHOICE_FALLBACK = "fallback"
    CHOICE_CANCEL = "cancel"

    def __init__(
        self,
        app_name: str,
        winget_id: Optional[str] = None,
        web_fallback: Optional[str] = None,
        store_query: Optional[str] = None,
        companion_name: str = "DARKI",
        parent=None,
    ):
        super().__init__(accent_hex=DEFAULT_PALETTE["accent"], parent=parent)
        self.app_name = app_name
        self.winget_id = winget_id
        self.web_fallback = web_fallback
        self.store_query = store_query or app_name
        self.companion_name = companion_name
        self.choice = self.CHOICE_CANCEL

        self.setWindowTitle(f"{self.companion_name} — Application Missing")
        self._setup_ui()
        self._go_to_step(0)

    def _setup_ui(self):
        self.setMinimumSize(500, 290)
        self.resize(500, 290)

        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)

        self.shell = PixelFrame(
            self,
            step=2,
            border_w=2,
            fill_hex=DEFAULT_PALETTE["panel"],
            border_hex=DEFAULT_PALETTE["amber"],
            draw_grid=True,
            glow_center_frac=(0.25, 0.25),
        )
        self.layout = QVBoxLayout(self.shell)
        self.layout.setContentsMargins(18, 16, 18, 16)
        self.layout.setSpacing(12)

        hdr_row = QHBoxLayout()
        hdr_row.addWidget(LedIndicator("busy", accent_hex=DEFAULT_PALETTE["amber"], size=8))
        self.title_label = QLabel()
        self.title_label.setFont(display_font(14, 850))
        self.title_label.setStyleSheet(f"color: {DEFAULT_PALETTE['amber']}; background: transparent;")
        hdr_row.addWidget(self.title_label, 1)
        self.layout.addLayout(hdr_row)

        self.desc_label = QLabel()
        self.desc_label.setWordWrap(True)
        self.desc_label.setFont(mono_font(9))
        self.desc_label.setStyleSheet(f"color: {DEFAULT_PALETTE['ink_2']}; background: transparent;")
        self.layout.addWidget(self.desc_label)

        self.progress_bar = QProgressBar()
        self.progress_bar.setStyleSheet(
            f"QProgressBar {{ background: {DEFAULT_PALETTE['bg']}; border: 2px solid {DEFAULT_PALETTE['line_hi']};"
            f" border-radius: 0px; text-align: center; color: {DEFAULT_PALETTE['ink']}; height: 18px;"
            f" font-family: {mono_css_stack()}; font-size: 10px; }}"
            f"QProgressBar::chunk {{ background: {DEFAULT_PALETTE['accent']}; border-radius: 0px; }}"
        )
        self.progress_bar.setVisible(False)
        self.layout.addWidget(self.progress_bar)
        self.layout.addStretch()

        self.btn_row = QHBoxLayout()
        self.btn_row.setSpacing(8)
        self.layout.addLayout(self.btn_row)
        root.addWidget(self.shell)

    def _clear_buttons(self):
        while self.btn_row.count():
            item = self.btn_row.takeAt(0)
            if w := item.widget():
                w.deleteLater()

    def _create_btn(self, text: str, is_accent: bool = False, is_danger: bool = False) -> PixelButton:
        variant = "primary" if is_accent else ("danger" if is_danger else "ghost")
        return PixelButton(text, variant=variant, step=2)

    def _add_btn(self, text: str, callback=None, *, is_accent: bool = False, is_danger: bool = False, enabled: bool = True):
        btn = self._create_btn(text, is_accent=is_accent, is_danger=is_danger)
        btn.setEnabled(enabled)
        if callback:
            btn.clicked.connect(callback)
        self.btn_row.addWidget(btn)
        return btn

    def _go_to_step(self, step: int):
        self._clear_buttons()
        self.progress_bar.setVisible(False)

        if step == 0:
            self.title_label.setText(f"APPLICATION MISSING: {self.app_name}")
            if self.winget_id:
                self.desc_label.setText(
                    f"'{self.app_name}' is not installed on this workstation.\n\n"
                    f"Let {self.companion_name} download and install it via winget?"
                )
                self._add_btn("✓ Install App", self._start_install, is_accent=True)
                self._add_btn("Next Option ->", lambda: self._go_to_step(2))
            else:
                self.desc_label.setText(
                    f"'{self.app_name}' is not installed and has no auto-installer.\n\nReview fallback routes."
                )
                self._add_btn("Check Alternatives ->", lambda: self._go_to_step(2), is_accent=True)
            self._add_btn("✕ Cancel", self.reject, is_danger=True)
            return

        if step == 1:
            self.title_label.setText(f"INSTALLING {self.app_name.upper()}...")
            self.desc_label.setText(f"{self.companion_name} is installing '{self.app_name}' via winget...")
            self.progress_bar.setVisible(True)
            self.progress_bar.setRange(0, 0)
            self._add_btn("Installing...", enabled=False)
            return

        alt_desc = (
            f"Open web version of '{self.app_name}'?\n\nTarget URL: {self.web_fallback}"
            if self.web_fallback else "Use default system alternative or local calendar entry?"
        )
        steps = {
            2: ("OPTION 2 // WEB ALTERNATIVE", alt_desc, "✓ Use Alternative", lambda: self._choose(self.CHOICE_ALTERNATIVE), 3, "✕ Cancel"),
            3: ("OPTION 3 // MICROSOFT STORE", f"Open Microsoft Store to search for '{self.app_name}'?", "✓ Open Store", lambda: self._choose(self.CHOICE_STORE), 4, "✕ Cancel"),
            4: ("OPTION 4 // LOCAL FALLBACK", "Run the default local system fallback route?", "✓ Run Fallback", lambda: self._choose(self.CHOICE_FALLBACK), None, "✕ Cancel"),
        }
        if step in steps:
            title, desc, yes_txt, yes_cb, nxt, cancel_txt = steps[step]
            self.title_label.setText(title)
            self.desc_label.setText(desc)
            self._add_btn(yes_txt, yes_cb, is_accent=True)
            if nxt is not None:
                self._add_btn("Next Option ->", lambda n=nxt: self._go_to_step(n))
            self._add_btn(cancel_txt, self.reject, is_danger=True)

    def _start_install(self):
        self._go_to_step(1)
        self.worker = WingetInstallWorker(self.winget_id)
        self.worker.finished.connect(self._on_install_finished)
        self.worker.start()

    def _on_install_finished(self, success: bool, message: str):
        if success:
            play_ui_cue("done")
            self._choose(self.CHOICE_INSTALL)
        else:
            play_ui_cue("error")
            from PyQt6.QtWidgets import QMessageBox
            QMessageBox.warning(self, "Installation Failed", f"Could not install automatically:\n{message}\n\nMoving to fallback options.")
            self._go_to_step(2)

    def _choose(self, choice: str):
        self.choice = choice
        self.accept()


class ReviewDialog(_SteppedDragDialog):
    """Stepped Cyber-HUD modal showing a drafted high-risk action for user approval."""

    def __init__(
        self,
        title: str,
        content: str,
        action_label: str = "Approve & Send",
        action_type: str = "",
        companion_name: str = "DARKI",
        parent=None,
    ):
        super().__init__(accent_hex=DEFAULT_PALETTE["accent"], parent=parent)
        self.setWindowTitle(f"{companion_name} — Review Required")
        self.action_type = action_type
        self._approved = False
        self._setup_ui(title, content, action_label)

    @staticmethod
    def _is_outlook_installed() -> bool:
        try:
            from orchestra.tools.system_executor import check_app_installation_status
            return bool(check_app_installation_status("outlook").get("installed"))
        except Exception:
            return False

    def _resolve_target_platform(self) -> str:
        static_map = {
            "terminal": "Local System Command (CMD/PowerShell)",
            "sandbox": "Python Code Sandbox",
            "file_delete": "Local File System",
        }
        if self.action_type in static_map:
            return static_map[self.action_type]
        if self.action_type in ("email", "meeting_schedule", "reminder_set"):
            has_outlook = self._is_outlook_installed()
            return {
                "email": "Microsoft Outlook" if has_outlook else "Default System Mail Client (mailto link)",
                "meeting_schedule": "Microsoft Outlook Calendar" if has_outlook else "Default Calendar App (.ics file)",
                "reminder_set": "Microsoft Outlook Tasks" if has_outlook else "Windows Task Scheduler (local popup alert)",
            }[self.action_type]
        return "Local System"

    def _setup_smtp_section(self, layout: QVBoxLayout):
        from orchestra.config import settings
        smtp_configured = bool(settings.smtp_server and settings.smtp_email and settings.smtp_password)

        self.smtp_widget = PixelFrame(
            step=2,
            border_w=2,
            fill_hex=DEFAULT_PALETTE["bg"],
            border_hex=DEFAULT_PALETTE["line_hi"],
        )
        smtp_layout = QVBoxLayout(self.smtp_widget)
        smtp_layout.setContentsMargins(10, 8, 10, 8)
        smtp_layout.setSpacing(6)

        warn_text = (
            "SMTP CONFIGURED — USING BACKGROUND SMTP"
            if smtp_configured
            else "SMTP REQUIRED FOR BACKGROUND EMAIL"
        )
        warning_label = QLabel(warn_text)
        warning_label.setFont(mono_font(8, bold=True))
        warning_label.setStyleSheet(
            f"color: {DEFAULT_PALETTE['lime'] if smtp_configured else DEFAULT_PALETTE['amber']}; background: transparent;"
        )
        smtp_layout.addWidget(warning_label)

        grid = QGridLayout()
        grid.setSpacing(6)
        self.smtp_server_input = QLineEdit(settings.smtp_server or "smtp.gmail.com")
        self.smtp_port_input = QLineEdit(str(settings.smtp_port or 587))
        self.smtp_email_input = QLineEdit(settings.smtp_email or "")
        self.smtp_email_input.setPlaceholderText("your_email@gmail.com")
        self.smtp_password_input = QLineEdit(settings.smtp_password or "")
        self.smtp_password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.smtp_password_input.setPlaceholderText("Gmail App Password")

        for r, lbl_txt in ((0, "SMTP:"), (1, "EMAIL:"), (2, "PASS:")):
            l = QLabel(lbl_txt)
            l.setFont(mono_font(8, bold=True))
            l.setStyleSheet(f"color: {DEFAULT_PALETTE['ink_2']}; background: transparent;")
            grid.addWidget(l, r, 0)
        grid.addWidget(self.smtp_server_input, 0, 1)
        pl = QLabel("PORT:")
        pl.setFont(mono_font(8, bold=True))
        pl.setStyleSheet(f"color: {DEFAULT_PALETTE['ink_2']}; background: transparent;")
        grid.addWidget(pl, 0, 2)
        grid.addWidget(self.smtp_port_input, 0, 3)
        grid.addWidget(self.smtp_email_input, 1, 1, 1, 3)
        grid.addWidget(self.smtp_password_input, 2, 1, 1, 3)
        smtp_layout.addLayout(grid)

        sw_row = QHBoxLayout()
        sw_lbl = QLabel("Save SMTP config to .env")
        sw_lbl.setFont(mono_font(8))
        sw_lbl.setStyleSheet(f"color: {DEFAULT_PALETTE['ink_2']}; background: transparent;")
        self.smtp_save_checkbox = PixelSwitch(checked=True)
        sw_row.addWidget(sw_lbl, 1)
        sw_row.addWidget(self.smtp_save_checkbox)
        smtp_layout.addLayout(sw_row)

        field_style = _cyber_input_qss(self._hud_accent)
        for inp in (self.smtp_server_input, self.smtp_port_input, self.smtp_email_input, self.smtp_password_input):
            inp.setStyleSheet(field_style)

        self.smtp_toggle_btn = PixelButton("⚙ SMTP Settings", variant="text", step=1)
        self.smtp_toggle_btn.setCheckable(True)
        toggle_smtp = lambda checked: (
            self.smtp_widget.setVisible(checked),
            self.setMinimumSize(500, 540 if checked else 380),
            self.resize(500, 540 if checked else 380),
        )
        self.smtp_toggle_btn.toggled.connect(toggle_smtp)
        layout.addWidget(self.smtp_toggle_btn)
        layout.addWidget(self.smtp_widget)
        self.smtp_toggle_btn.setChecked(not smtp_configured)
        toggle_smtp(not smtp_configured)

    def _setup_ui(self, title: str, content: str, action_label: str):
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)

        self.shell = PixelFrame(
            self,
            step=2,
            border_w=2,
            fill_hex=DEFAULT_PALETTE["panel"],
            border_hex=DEFAULT_PALETTE["amber"] if self.action_type == "file_delete" else DEFAULT_PALETTE["accent"],
            draw_grid=True,
            glow_center_frac=(0.2, 0.2),
        )
        layout = QVBoxLayout(self.shell)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)

        hdr = QHBoxLayout()
        hdr.addWidget(LedIndicator("busy", accent_hex=DEFAULT_PALETTE["amber"], size=8))
        title_label = QLabel(title.upper())
        title_label.setFont(display_font(14, 850))
        title_label.setStyleSheet(f"color: {DEFAULT_PALETTE['amber']}; background: transparent;")
        hdr.addWidget(title_label, 1)
        layout.addLayout(hdr)

        target_label = QLabel(f"DESTINATION // {self._resolve_target_platform()}")
        target_label.setFont(mono_font(8, bold=True))
        target_label.setStyleSheet(
            f"color: {DEFAULT_PALETTE['ink_2']}; background: {DEFAULT_PALETTE['bg']};"
            f" border: 1px solid {DEFAULT_PALETTE['line']}; padding: 5px 8px;"
        )
        layout.addWidget(target_label)

        self.content_edit = QTextEdit()
        self.content_edit.setPlainText(content)
        self.content_edit.setReadOnly(True)
        self.content_edit.setStyleSheet(_text_edit_qss(editable=False))
        layout.addWidget(self.content_edit)

        if self.action_type == "email":
            self._setup_smtp_section(layout)
        else:
            self.setMinimumSize(500, 380)
            self.resize(500, 380)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        reject_btn = PixelButton("✕ Reject", variant="danger", step=2)
        reject_btn.setMinimumWidth(96)
        reject_btn.clicked.connect(self.reject)

        self.edit_btn = PixelButton("📝 Edit", variant="ghost", step=2)
        self.edit_btn.setMinimumWidth(96)
        self.edit_btn.clicked.connect(self._toggle_edit)

        # Strictly ONE solid primary button
        approve_btn = PixelButton(f"✓ {action_label}", variant="primary", step=2)
        approve_btn.setMinimumWidth(148)
        approve_btn.clicked.connect(self._approve)

        btn_row.addStretch()
        for b in (reject_btn, self.edit_btn, approve_btn):
            btn_row.addWidget(b)
        layout.addLayout(btn_row)
        root.addWidget(self.shell)

    def _toggle_edit(self):
        will_edit = self.content_edit.isReadOnly()
        self.content_edit.setReadOnly(not will_edit)
        self.content_edit.setStyleSheet(_text_edit_qss(editable=will_edit, accent=self._hud_accent))
        self.edit_btn.setText("🔒 Lock" if will_edit else "📝 Edit")

    def _approve(self):
        play_ui_cue("done")
        self._approved = True
        self.accept()

    def was_approved(self) -> bool:
        return self._approved

    def get_edited_content(self) -> str:
        return self.content_edit.toPlainText()

    def get_smtp_details(self) -> dict:
        if self.action_type == "email" and hasattr(self, "smtp_server_input"):
            port_s = self.smtp_port_input.text().strip()
            return {
                "smtp_server": self.smtp_server_input.text().strip(),
                "smtp_port": int(port_s) if port_s.isdigit() else 587,
                "smtp_email": self.smtp_email_input.text().strip(),
                "smtp_password": self.smtp_password_input.text().strip(),
                "save_to_env": self.smtp_save_checkbox.isChecked(),
            }
        return {}


class SettingsDialog(_SteppedDragDialog):
    """
    Stepped Cyber-HUD Settings Command Panel:
      - Zero border-radius 20-vertex `.px` frame + 8x8 dot-grid
      - Strictly `#78ffe2` / `#28c4b8` Cyber Mint default accent (with optional persona tint toggle)
      - PixelSwitch controls (`voice`, `context`, `autostart`, `sfx`, `tint`)
      - Non-scrolling paginated AI Provider section (`Prev / Page X of Y / Next`) with dissolve fade
      - Zero-shift `InlineConfirmButton` for Clear Chat + Setup Wizard launcher
      - Strictly ONE solid primary button (`✓ Save`)
    """

    character_switched = pyqtSignal(dict)
    open_dashboard_requested = pyqtSignal()
    clear_chat_requested = pyqtSignal()

    def __init__(
        self,
        active_character: Optional[Dict] = None,
        characters: Optional[List[Dict]] = None,
        parent=None,
    ):
        self._active_character = dict(active_character or {})
        self._characters = list(characters or [])
        self._ensure_character_defaults()

        pal = resolve_theme_palette(self._active_character)
        super().__init__(accent_hex=pal["accent"], parent=parent)
        self._palette = pal
        self._accent = pal["accent"]
        self._opened_dashboard = False
        self._page_fade_anim: Optional[QPropertyAnimation] = None

        self.setWindowTitle(f"{self._active_character.get('name', 'DARKI')} — Settings")
        self.setMinimumWidth(580)
        if _HAS_FLUENT:
            try:
                setTheme(Theme.DARK)
                setThemeColor("#FF5B00")
            except Exception:
                pass
        self._setup_ui()

    def _ensure_character_defaults(self):
        if not self._characters:
            try:
                from orchestra.characters.registry import BUILTIN_CHARACTERS
                self._characters = [prof.to_dict() for prof in BUILTIN_CHARACTERS.values()]
            except Exception:
                self._characters = [
                    {"id": "jarvis", "name": "J.A.R.V.I.S.", "avatar_emoji": "🔷", "role_badge": "Work & Research"},
                    {"id": "darki", "name": "DARKI", "avatar_emoji": "🤖", "role_badge": "Fun & Creative"},
                    {"id": "anime", "name": "Aiko", "avatar_emoji": "🌸", "role_badge": "Anime Companion"},
                ]
        if not self._active_character:
            self._active_character = dict(self._characters[0])

    @staticmethod
    def _make_section(spacing: int = 8) -> tuple[PixelFrame, QVBoxLayout]:
        box = PixelFrame(
            step=2,
            border_w=2,
            fill_hex=DEFAULT_PALETTE["bg"],
            border_hex=DEFAULT_PALETTE["line_hi"],
            draw_grid=False,
        )
        box.setObjectName("SettingsSection")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(spacing)
        return box, lay

    def _section_header(self, text: str) -> QLabel:
        hdr = QLabel(text.upper())
        hdr.setFont(mono_font(9, bold=True))
        hdr.setStyleSheet(f"color: {self._accent}; background: transparent; letter-spacing: 0.7px;")
        return hdr

    def _build_persona_section(self) -> PixelFrame:
        box, lay = self._make_section(8)
        lay.addWidget(self._section_header("Companion Persona"))

        row = QHBoxLayout()
        row.setSpacing(8)
        self.companion_combo = QComboBox()
        for prof in self._characters:
            cid = prof.get("id", "")
            self.companion_combo.addItem(f"{prof.get('avatar_emoji', '🤖')} {prof.get('name', cid)} — {prof.get('role_badge', '')}", cid)
        if (cur_idx := self.companion_combo.findData(self._active_character.get("id", "darki"))) >= 0:
            self.companion_combo.setCurrentIndex(cur_idx)
        row.addWidget(self.companion_combo, 1)

        self.customize_btn = PixelButton("Customize...", variant="ghost", step=2)
        self.customize_btn.setMinimumWidth(112)
        self.customize_btn.clicked.connect(self._on_customize_companion)
        row.addWidget(self.customize_btn)
        lay.addLayout(row)
        return box

    def _add_switch_row(self, layout: QVBoxLayout, label_text: str, checked: bool) -> PixelSwitch:
        row = QHBoxLayout()
        row.setSpacing(8)
        lbl = QLabel(label_text)
        lbl.setFont(mono_font(9))
        lbl.setStyleSheet(f"color: {DEFAULT_PALETTE['ink_2']}; background: transparent;")
        sw = PixelSwitch(checked=checked, accent_hex=self._accent)
        row.addWidget(lbl, 1)
        row.addWidget(sw)
        layout.addLayout(row)
        return sw

    def _build_prefs_section(self, settings) -> PixelFrame:
        box, lay = self._make_section(7)
        lay.addWidget(self._section_header("Assistant & HUD Preferences"))

        name_row = QHBoxLayout()
        name_row.setSpacing(8)
        name_lbl = QLabel("YOUR NAME:")
        name_lbl.setFont(mono_font(8, bold=True))
        name_lbl.setMinimumWidth(90)
        name_lbl.setStyleSheet(f"color: {DEFAULT_PALETTE['ink_2']}; background: transparent;")
        self.user_name_input = QLineEdit(getattr(settings, "user_name", "Suyash") or "Suyash")
        self.user_name_input.setPlaceholderText("Your preferred name")
        name_row.addWidget(name_lbl)
        name_row.addWidget(self.user_name_input, 1)
        lay.addLayout(name_row)

        self.voice_checkbox = self._add_switch_row(lay, "Spoken voice replies (TTS)", bool(getattr(settings, "voice_enabled", False)))
        self.context_checkbox = self._add_switch_row(lay, "Active window context awareness", bool(getattr(settings, "context_awareness", True)))
        self._initial_autostart = self._read_autostart_state(settings)
        self.autostart_checkbox = self._add_switch_row(lay, "Launch silently at Windows login", self._initial_autostart)
        self.sfx_checkbox = self._add_switch_row(lay, "Cyber-HUD sound cues", bool(getattr(settings, "ui_sound_effects_enabled", True)))
        self.tint_checkbox = self._add_switch_row(lay, "Tint HUD to active persona accent", bool(getattr(settings, "character_tint_enabled", False)))
        return box

    @staticmethod
    def _read_autostart_state(settings) -> bool:
        try:
            from orchestra.darki_main import is_autostart_enabled
            return bool(is_autostart_enabled())
        except Exception:
            return bool(getattr(settings, "autostart_enabled", True))

    def _build_keys_section(self, api_keys, settings) -> PixelFrame:
        """Paginated non-scrolling provider key panel (`Page 1 of 2` / `Page 2 of 2`)."""
        box, lay = self._make_section(8)
        status_map = api_keys.validate()

        hdr_row = QHBoxLayout()
        hdr_row.setSpacing(6)
        hdr_row.addWidget(self._section_header("AI Providers"))
        hdr_row.addStretch()
        for pname, label in (("GROQ", "Groq"), ("GEMINI", "Gemini"), ("NVIDIA_NIM", "NIM"), ("OPENROUTER", "OpenRouter"), ("OLLAMA", "Ollama")):
            ok = any(k.name == pname and v for k, v in status_map.items())
            chip = QWidget()
            chip.setStyleSheet(f"background: {DEFAULT_PALETTE['panel']}; border: 1px solid {DEFAULT_PALETTE['line']};")
            cl = QHBoxLayout(chip)
            cl.setContentsMargins(5, 2, 6, 2)
            cl.setSpacing(4)
            cl.addWidget(LedIndicator("on" if ok else "off", accent_hex=self._accent, size=6))
            tl = QLabel(label)
            tl.setFont(mono_font(7, bold=True))
            tl.setStyleSheet(f"color: {DEFAULT_PALETTE['ink'] if ok else DEFAULT_PALETTE['ink_3']}; border: none; background: transparent;")
            cl.addWidget(tl)
            hdr_row.addWidget(chip)
        lay.addLayout(hdr_row)

        # Instantiate all QLineEdit fields up front across 2 crisp pages
        self.groq_key_input = QLineEdit()
        self.gemini_key_input = QLineEdit()
        self.nim_key_input = QLineEdit()
        self.openrouter_key_input = QLineEdit()
        self.openrouter_model_input = QLineEdit(
            getattr(settings, "openrouter_model", "openrouter/free")
            or "openrouter/free"
        )
        self.openrouter_model_input.setPlaceholderText("openrouter/free")

        self.provider_stack = QStackedWidget()
        self._stack_opacity = QGraphicsOpacityEffect(self.provider_stack)
        self._stack_opacity.setOpacity(1.0)
        self.provider_stack.setGraphicsEffect(self._stack_opacity)

        p1 = QWidget()
        p1.setStyleSheet("background: transparent;")
        g1 = QGridLayout(p1)
        g1.setContentsMargins(0, 0, 0, 0)
        g1.setSpacing(6)
        for idx, (label_txt, field, ph) in enumerate((
            ("GROQ KEY:", self.groq_key_input, "Optional gsk_... key (blank keeps current)"),
            ("GEMINI KEY:", self.gemini_key_input, "Optional AIza... key (blank keeps current)"),
            ("NVIDIA NIM:", self.nim_key_input, "Optional nvapi-... key (blank keeps current)"),
        )):
            field.setEchoMode(QLineEdit.EchoMode.Password)
            field.setPlaceholderText(ph)
            lbl = QLabel(label_txt)
            lbl.setFont(mono_font(8, bold=True))
            lbl.setMinimumWidth(96)
            lbl.setStyleSheet(f"color: {DEFAULT_PALETTE['ink_2']}; background: transparent;")
            g1.addWidget(lbl, idx, 0)
            g1.addWidget(field, idx, 1)

        p2 = QWidget()
        p2.setStyleSheet("background: transparent;")
        g2 = QGridLayout(p2)
        g2.setContentsMargins(0, 0, 0, 0)
        g2.setSpacing(6)
        self.openrouter_key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.openrouter_key_input.setPlaceholderText("Optional sk-or-... key (blank keeps current)")
        for idx, (label_txt, field) in enumerate((
            ("OPENROUTER:", self.openrouter_key_input),
            ("HERMES MODEL:", self.openrouter_model_input),
        )):
            lbl = QLabel(label_txt)
            lbl.setFont(mono_font(8, bold=True))
            lbl.setMinimumWidth(96)
            lbl.setStyleSheet(f"color: {DEFAULT_PALETTE['ink_2']}; background: transparent;")
            g2.addWidget(lbl, idx, 0)
            g2.addWidget(field, idx, 1)

        self.provider_stack.addWidget(p1)
        self.provider_stack.addWidget(p2)
        lay.addWidget(self.provider_stack)

        pag_row = QHBoxLayout()
        pag_row.setSpacing(8)
        self.prev_page_btn = PixelButton("<- Prev", variant="ghost", step=1)
        self.prev_page_btn.setFixedWidth(84)
        self.prev_page_btn.clicked.connect(lambda: self._switch_provider_page(0))
        self.page_lbl = QLabel("PAGE 1 OF 2")
        self.page_lbl.setFont(mono_font(8, bold=True))
        self.page_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.page_lbl.setStyleSheet(f"color: {DEFAULT_PALETTE['ink_3']}; background: transparent;")
        self.next_page_btn = PixelButton("Next ->", variant="ghost", step=1)
        self.next_page_btn.setFixedWidth(84)
        self.next_page_btn.clicked.connect(lambda: self._switch_provider_page(1))
        pag_row.addWidget(self.prev_page_btn)
        pag_row.addWidget(self.page_lbl, 1)
        pag_row.addWidget(self.next_page_btn)
        lay.addLayout(pag_row)
        self._update_pagination_ui(0)
        return box

    def _update_pagination_ui(self, idx: int):
        self.prev_page_btn.setEnabled(idx > 0)
        self.next_page_btn.setEnabled(idx < 1)
        self.page_lbl.setText(f"PAGE {idx + 1} OF 2")

    def _switch_provider_page(self, idx: int):
        idx = max(0, min(1, idx))
        if self.provider_stack.currentIndex() == idx:
            return
        play_ui_cue("click")
        self.provider_stack.setCurrentIndex(idx)
        self._update_pagination_ui(idx)
        if QGuiApplication.platformName() != "offscreen":
            self._stack_opacity.setOpacity(0.15)
            anim = QPropertyAnimation(self._stack_opacity, b"opacity", self)
            anim.setDuration(160)
            anim.setStartValue(0.15)
            anim.setEndValue(1.0)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._page_fade_anim = anim
            anim.start()

    def _build_footer(self) -> QHBoxLayout:
        footer = QHBoxLayout()
        footer.setSpacing(6)
        self.dashboard_btn = PixelButton("🌐 Dashboard", variant="ghost", step=2)
        self.dashboard_btn.setMinimumWidth(104)
        self.wizard_btn = PixelButton("Wizard", variant="ghost", step=2)
        self.wizard_btn.setMinimumWidth(76)
        self.clear_chat_btn = InlineConfirmButton(idle_text="Clear", confirm_text="Confirm", min_w=84)
        cancel_btn = PixelButton("Cancel", variant="text", step=2)
        cancel_btn.setMinimumWidth(74)
        # Strictly ONE solid accent button per view
        self.save_btn = PixelButton("✓ Save", variant="primary", accent_hex=self._accent, step=2)
        self.save_btn.setMinimumWidth(104)

        self.dashboard_btn.clicked.connect(self._on_open_dashboard)
        self.wizard_btn.clicked.connect(self._on_open_setup_wizard)
        self.clear_chat_btn.confirmed.connect(self._on_clear_chat)
        cancel_btn.clicked.connect(self.reject)
        self.save_btn.clicked.connect(self._on_save)

        footer.addWidget(self.dashboard_btn)
        footer.addWidget(self.wizard_btn)
        footer.addWidget(self.clear_chat_btn)
        footer.addStretch()
        footer.addWidget(cancel_btn)
        footer.addWidget(self.save_btn)
        return footer

    def _setup_ui(self):
        from orchestra.config import api_keys, settings

        self.setStyleSheet(_cyber_input_qss(self._accent))
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 4)

        self.shell = PixelFrame(
            self,
            step=2,
            border_w=2,
            fill_hex=DEFAULT_PALETTE["panel"],
            border_hex=self._accent,
            draw_grid=True,
            glow_center_frac=(0.18, 0.12),
        )
        layout = QVBoxLayout(self.shell)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        hdr_row = QHBoxLayout()
        hdr_row.addWidget(LedIndicator("on", accent_hex="#FF5B00", size=8))
        title = QLabel(f"{self._active_character.get('name', 'DARKI')} // STUDIO CONSOLE")
        title.setFont(display_font(13, 850))
        title.setStyleSheet(f"color: {DEFAULT_PALETTE['ink']}; background: transparent; letter-spacing: 1.5px;")
        hdr_row.addWidget(title, 1)
        close_btn = PixelButton("✕", variant="text", step=1)
        close_btn.setFixedSize(28, 28)
        close_btn.clicked.connect(self.reject)
        hdr_row.addWidget(close_btn)
        layout.addLayout(hdr_row)

        if _HAS_FLUENT:
            self.nav_pivot = Pivot(self.shell)
            self.nav_pivot.addItem("tab_keys", "🧠 Intelligence & Keys")
            self.nav_pivot.addItem("tab_prefs", "⚡ Preferences & Voice")
            self.nav_pivot.addItem("tab_persona", "🎭 Companion Persona")
            layout.addWidget(self.nav_pivot)

            self.content_stack = QStackedWidget(self.shell)
            self.content_stack.addWidget(self._build_keys_section(api_keys, settings))
            self.content_stack.addWidget(self._build_prefs_section(settings))
            self.content_stack.addWidget(self._build_persona_section())
            layout.addWidget(self.content_stack, 1)

            self.nav_pivot.currentItemChanged.connect(
                lambda item_id: self.content_stack.setCurrentIndex(
                    ["tab_keys", "tab_prefs", "tab_persona"].index(item_id)
                    if item_id in ["tab_keys", "tab_prefs", "tab_persona"] else 0
                )
            )
        else:
            layout.addWidget(self._build_keys_section(api_keys, settings))
            layout.addWidget(self._build_prefs_section(settings))
            layout.addWidget(self._build_persona_section())

        layout.addLayout(self._build_footer())
        root.addWidget(self.shell)

    def _on_open_setup_wizard(self):
        from .setup_wizard import SetupWizardDialog
        wiz = SetupWizardDialog(
            characters=self._characters,
            active_character_id=self._active_character.get("id", "darki"),
            parent=self,
        )
        if wiz.exec() == QDialog.DialogCode.Accepted:
            self.accept()

    def _on_customize_companion(self):
        from .character_switcher import CharacterCustomizeDialog
        sel_id = self.companion_combo.currentData() or self._active_character.get("id", "darki")
        profile = next((c for c in self._characters if c.get("id") == sel_id), self._active_character)
        dlg = CharacterCustomizeDialog(profile, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.updated_data:
            self.character_switched.emit(dlg.updated_data)
            active = dlg.updated_data.get("active")
            if active:
                self._active_character = active
            if isinstance(dlg.updated_data.get("characters"), list):
                self._characters = dlg.updated_data["characters"]

    def _on_open_dashboard(self):
        self._opened_dashboard = True
        self.open_dashboard_requested.emit()
        self.accept()

    def showEvent(self, event):
        super().showEvent(event)
        self.adjustSize()
        self.resize(max(560, self.width()), self.height())
        if QGuiApplication.platformName() != "offscreen":
            crt_beam_open(self, target_height=self.height(), duration_ms=220)

    def _on_clear_chat(self):
        play_ui_cue("click")
        try:
            requests.post(f"{API_BASE}/api/clear", timeout=2)
        except Exception:
            pass
        self.clear_chat_requested.emit()
        self.clear_chat_btn.setText("✓ Cleared")

    @staticmethod
    def _post_best_effort(path: str, payload: dict):
        try:
            return requests.post(f"{API_BASE}{path}", json=payload, timeout=3)
        except Exception:
            return None

    def _on_save(self):
        from orchestra.config import PROJECT_ROOT, set_openrouter_model, settings, write_env_updates

        user_name = self.user_name_input.text().strip() or settings.user_name
        voice_enabled = self.voice_checkbox.isChecked()
        context_awareness = self.context_checkbox.isChecked()
        autostart_enabled = self.autostart_checkbox.isChecked()
        sfx_enabled = self.sfx_checkbox.isChecked()
        tint_enabled = self.tint_checkbox.isChecked()
        openrouter_model = set_openrouter_model(self.openrouter_model_input.text())

        settings.user_name = user_name
        settings.voice_enabled = voice_enabled
        settings.context_awareness = context_awareness
        settings.autostart_enabled = autostart_enabled
        settings.ui_sound_effects_enabled = sfx_enabled
        settings.character_tint_enabled = tint_enabled

        if not os.environ.get("PYTEST_CURRENT_TEST"):
            try:
                write_env_updates(
                    PROJECT_ROOT / ".env",
                    {
                        "UI_SOUND_EFFECTS_ENABLED": "true" if sfx_enabled else "false",
                        "CHARACTER_TINT_ENABLED": "true" if tint_enabled else "false",
                    },
                    sync_os_env=True,
                )
            except Exception:
                pass

        payload = {
            "user_name": user_name,
            "voice_enabled": voice_enabled,
            "context_awareness": context_awareness,
            "openrouter_model": openrouter_model,
            "ui_sound_effects_enabled": sfx_enabled,
            "character_tint_enabled": tint_enabled,
        }
        if autostart_enabled != getattr(self, "_initial_autostart", autostart_enabled):
            payload["autostart_enabled"] = autostart_enabled
            try:
                from orchestra.darki_main import set_autostart_enabled
                set_autostart_enabled(autostart_enabled)
            except Exception:
                pass

        self._post_best_effort("/api/settings", payload)

        if (sel_id := self.companion_combo.currentData()) and sel_id != self._active_character.get("id"):
            if (resp := self._post_best_effort("/api/character", {"character_id": sel_id})) and resp.status_code == 200:
                self.character_switched.emit(resp.json())

        key_map = (
            ("groq_api_key", self.groq_key_input),
            ("gemini_api_key", self.gemini_key_input),
            ("nvidia_nim_api_key", self.nim_key_input),
            ("openrouter_api_key", self.openrouter_key_input),
        )
        if key_payload := {k: val for k, field in key_map if (val := field.text().strip())}:
            self._post_best_effort("/api/keys", key_payload)

        play_ui_cue("done")
        self.accept()
