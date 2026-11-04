"""
OrchestraAI — DARKI Desktop Widget
====================================
Floating transparent robot widget that lives on the Windows desktop.
Draggable, always-on-top, with a chat bubble popup for quick commands
and a review-and-proceed dialog for actions requiring approval.
"""

import sys
import json
import threading
import requests
from pathlib import Path
from typing import Optional

from PyQt6.QtWidgets import (
    QApplication, QWidget, QLabel, QVBoxLayout, QHBoxLayout,
    QPushButton, QLineEdit, QTextEdit, QTextBrowser, QSystemTrayIcon,
    QMenu, QDialog, QScrollArea, QFrame, QGraphicsDropShadowEffect,
    QSizePolicy, QGridLayout, QCheckBox, QSizeGrip,
)
from PyQt6.QtCore import (
    Qt, QPoint, QTimer, QSize, pyqtSignal, QThread, QPropertyAnimation, QElapsedTimer,
    QEasingCurve, QRect, QEvent,
)
from PyQt6.QtGui import (
    QPixmap, QPainter, QColor, QFont, QIcon, QBrush, QPen,
    QLinearGradient, QRadialGradient, QFontDatabase, QAction,
    QCursor,
)


# ============================================================
# Color Palette
# ============================================================
COLORS = {
    "bg_dark": QColor(15, 23, 42),          # Slate 900
    "bg_card": QColor(30, 41, 59, 230),     # Slate 800 with alpha
    "bg_input": QColor(15, 23, 42, 200),
    "accent_blue": QColor(59, 130, 246),
    "accent_green": QColor(16, 185, 129),
    "accent_red": QColor(239, 68, 68),
    "accent_yellow": QColor(245, 158, 11),
    "accent_cyan": QColor(0, 220, 220),
    "text_primary": QColor(248, 250, 252),
    "text_muted": QColor(148, 163, 184),
    "border": QColor(255, 255, 255, 20),
    "border_accent": QColor(59, 130, 246, 80),
}

API_BASE = "http://127.0.0.1:8000"


def parse_edited_fields(text: str) -> dict:
    """Parses key-value headers and body/message from edited text."""
    lines = text.split("\n")
    fields = {}
    body_lines = []
    parsing_body = False
    
    for line in lines:
        if parsing_body:
            body_lines.append(line)
            continue
            
        stripped = line.strip()
        if stripped == "":
            parsing_body = True
            continue
            
        lower_line = stripped.lower()
        if lower_line.startswith("to:"):
            fields["to"] = stripped[3:].strip()
        elif lower_line.startswith("subject:"):
            fields["subject"] = stripped[8:].strip()
        elif lower_line.startswith("date:"):
            fields["date"] = stripped[5:].strip()
        elif lower_line.startswith("time:"):
            fields["time"] = stripped[5:].strip()
        elif lower_line.startswith("duration:"):
            dur_str = stripped[9:].replace("minutes", "").replace("mins", "").replace("minute", "").strip()
            fields["duration"] = int(dur_str) if dur_str.isdigit() else 60
        elif lower_line.startswith("message:"):
            fields["message"] = stripped[8:].strip()
        elif lower_line.startswith("code:"):
            parsing_body = True
            body_lines.append(stripped[5:].strip())
        elif lower_line.startswith("command:"):
            parsing_body = True
            body_lines.append(stripped[8:].strip())
        else:
            # If no header matches, treat it as starting the body
            parsing_body = True
            body_lines.append(line)
            
    fields["body"] = "\n".join(body_lines).strip()
    return fields


# ============================================================
# Worker Thread for API Calls
# ============================================================
class ChatWorker(QThread):
    """Runs chat API call in background to avoid freezing the UI."""
    finished = pyqtSignal(dict)
    error = pyqtSignal(str)

    def __init__(self, prompt: str, provider_override: str = ""):
        super().__init__()
        self.prompt = prompt
        self.provider_override = provider_override

    def run(self):
        try:
            resp = requests.post(
                f"{API_BASE}/api/chat",
                json={"prompt": self.prompt, "provider_override": self.provider_override},
                timeout=60,
            )
            if resp.status_code == 200:
                self.finished.emit(resp.json())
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
                    err_msg = f"Server returned status {resp.status_code}. Retrying or check backend console."
                self.error.emit(err_msg)
        except requests.exceptions.ConnectionError:
            self.error.emit("Could not reach DARKI background server. Please ensure DARKI is running.")
        except requests.exceptions.Timeout:
            self.error.emit("Request timed out. The AI model took too long to respond.")
        except Exception as e:
            self.error.emit(f"Connection error: {str(e)}")


# ============================================================
# Robot Painter — draws the DARKI robot using Qt primitives
# ============================================================
class RobotWidget(QLabel):
    """Draws the DARKI robot mascot as a painted widget."""

    def __init__(self, size: int = 80, parent=None):
        super().__init__(parent)
        self.robot_size = size
        self.setFixedSize(size, size + 75)  # Add some extra vertical space for bubble and floating/shadow
        self._eye_color = COLORS["accent_cyan"]
        self._antenna_color = COLORS["accent_green"]
        self._state = "idle"  # idle, listening, success, error, thinking, greeting, approval
        self._blink_timer = QTimer(self)
        self._blink_timer.timeout.connect(self._toggle_blink)
        self._blink_timer.start(3000)
        self._eyes_open = True

        # Idle gesture rotation: randomly pick from sports animations
        import random
        self._idle_gestures = ["basketball", "football", "golf"]
        self._idle_gesture = random.choice(self._idle_gestures)

        # Hover animation variables
        self._tick = 0
        self._hover_offset = 0.0
        self._hover_timer = QTimer(self)
        self._hover_timer.timeout.connect(self._update_hover)
        self._hover_timer.start(25) # 40 fps

        # Frame animation variables for transparent Animated WebP
        self._movies = {}
        self._frame_cache = {}
        self._anim_timer = QTimer(self)
        self._anim_timer.timeout.connect(self.update)
        self._anim_timer.start(16)  # High-frequency 60 FPS update timer

    def _update_hover(self):
        import math
        self._tick = (self._tick + 3) % 360
        # Hover up and down by 4 pixels
        self._hover_offset = 4.0 * math.sin(math.radians(self._tick))
        self.update()

    def set_state(self, state: str):
        self._state = state
        if state == "listening":
            self._eye_color = COLORS["accent_yellow"]
            self._antenna_color = COLORS["accent_yellow"]
        elif state == "success":
            self._eye_color = COLORS["accent_green"]
            self._antenna_color = COLORS["accent_green"]
        elif state == "error":
            self._eye_color = COLORS["accent_red"]
            self._antenna_color = COLORS["accent_red"]
        elif state == "approval":
            self._eye_color = COLORS["accent_yellow"]
            self._antenna_color = COLORS["accent_yellow"]
        else:
            self._eye_color = COLORS["accent_cyan"]
            self._antenna_color = COLORS["accent_green"]
            # Pick a new random idle gesture when entering idle
            if state == "idle":
                import random
                self._idle_gesture = random.choice(self._idle_gestures)
            
        self.update()

    def _toggle_blink(self):
        self._eyes_open = not self._eyes_open
        self.update()
        if not self._eyes_open:
            QTimer.singleShot(150, self._open_eyes)

    def _open_eyes(self):
        self._eyes_open = True
        self.update()

    def _get_movie(self, file_path: Path):
        path_str = str(file_path)
        if path_str not in self._movies:
            from PyQt6.QtGui import QMovie
            movie = QMovie(path_str)
            movie.start()
            self._movies[path_str] = movie
        return self._movies[path_str]

    def paintEvent(self, event):
        import math
        from pathlib import Path
        import sys
        
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        s = self.robot_size
        cx = s // 2
        y_offset = self._hover_offset
        
        # --- Draw Floating Shadow ---
        shadow_y = s + 60
        shadow_max_w = int(s * 0.5)
        shadow_h = int(s * 0.06)
        scale_factor = 1.0 - (y_offset / 10.0)
        shadow_w = int(shadow_max_w * (0.8 + 0.2 * scale_factor))
        shadow_alpha = int(40 * (1.0 - 0.25 * scale_factor))
        shadow_alpha = max(10, min(shadow_alpha, 80))
        
        shadow_color = QColor(0, 0, 0, shadow_alpha)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(shadow_color))
        painter.drawEllipse(cx - shadow_w // 2, int(shadow_y), shadow_w, shadow_h)
        
        # --- Draw Robot Image (Animated WebP) ---
        if getattr(sys, 'frozen', False):
            base_dir = Path(sys._MEIPASS)
        else:
            base_dir = Path(__file__).parent.parent
            
        if self._state == "thinking":
            webp_file = base_dir / "orchestra" / "static" / "working.webp"
        elif self._state in ["listening", "greeting"]:
            webp_file = base_dir / "orchestra" / "static" / "hii.webp"
        elif self._state == "success":
            webp_file = base_dir / "orchestra" / "static" / "taskfinished.webp"
        elif self._state == "idle":
            webp_file = base_dir / "orchestra" / "static" / f"{self._idle_gesture}.webp"
        else:
            webp_file = base_dir / "orchestra" / "static" / "hii.webp"
                
        scaled = None
        if webp_file.exists():
            movie = self._get_movie(webp_file)
            frame_no = movie.currentFrameNumber()
            cache_key = (str(webp_file), frame_no)
            if cache_key in self._frame_cache:
                scaled = self._frame_cache[cache_key]
            else:
                pixmap = movie.currentPixmap()
                if not pixmap.isNull():
                    scaled = pixmap.scaled(s - 10, s - 10, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                    # Real-time green-screen chroma key removal
                    from PyQt6.QtGui import QImage
                    img = scaled.toImage().convertToFormat(QImage.Format.Format_ARGB32)
                    c = img.pixelColor(0, 0)
                    if c.alpha() > 80 and c.green() > 45 and c.green() > c.red() * 1.05 and c.green() > c.blue() * 1.05:
                        try:
                            import numpy as np
                            ptr = img.bits()
                            ptr.setsize(img.sizeInBytes())
                            w, h = img.width(), img.height()
                            arr = np.frombuffer(ptr, np.uint8).reshape((h, w, 4))
                            b, g, r = arr[:,:,0], arr[:,:,1], arr[:,:,2]
                            g_mask = (g > 48) & (g > r.astype(int) * 1.05) & (g > b.astype(int) * 1.05)
                            arr[g_mask, 3] = 0
                            scaled = QPixmap.fromImage(img)
                        except Exception:
                            pass
                    self._frame_cache[cache_key] = scaled
            
        if scaled:
            px_x = cx - scaled.width() // 2
            px_y = self.height() - scaled.height() + int(y_offset)
            painter.drawPixmap(px_x, px_y, scaled)
            
        # --- Draw Speech Bubbles based on state ---
        bubble_img_name = None
        if self._state == "greeting":
            bubble_img_name = "hi_bubble.png"
        elif self._state == "success":
            bubble_img_name = "done_bubble.png"
        elif self._state == "approval":
            bubble_img_name = "approve_bubble.png"

        if bubble_img_name:
            bubble_path = base_dir / "orchestra" / "static" / bubble_img_name
            if bubble_path.exists():
                bubble_pixmap = QPixmap(str(bubble_path))
                bubble_w = int(s * 0.76)
                bubble_h = int(s * 0.58)
                scaled_bubble = bubble_pixmap.scaled(
                    bubble_w, bubble_h,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation
                )
                bx = cx - scaled_bubble.width() // 2 + 10
                by = int(5 + y_offset)
                painter.drawPixmap(bx, by, scaled_bubble)


class ChatBubblePopup(QWidget):
    """Glassmorphic chat popup for quick commands."""
    send_message = pyqtSignal(str)
    open_full_chat = pyqtSignal()
    cancel_task = pyqtSignal()
    trigger_voice = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.resize(380, 540)
        self.setMinimumSize(320, 420)
        self.setMaximumSize(600, 800)

        self.chat_history: list = []
        self._setup_ui()
        self.load_recent_history()

    def _setup_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(10, 10, 10, 10)

        # Container Card with modern futuristic glassmorphism
        self.card = QFrame(self)
        self.card.setObjectName("ChatCard")
        self.card.setStyleSheet("""
            QFrame#ChatCard {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 rgba(22, 27, 38, 0.94),
                    stop:1 rgba(13, 17, 25, 0.97));
                border: 1px solid rgba(255, 255, 255, 0.16);
                border-radius: 24px;
            }
        """)
        card_layout = QVBoxLayout(self.card)
        card_layout.setContentsMargins(16, 14, 16, 14)
        card_layout.setSpacing(10)

        # Header with branding, expand, cancel, and switch off buttons
        header = QHBoxLayout()
        header.setSpacing(8)
        
        title_icon = QLabel()
        logo_path = Path(__file__).resolve().parent / "static" / "logo.png"
        if logo_path.exists():
            pix = QPixmap(str(logo_path)).scaled(20, 20, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            title_icon.setPixmap(pix)
        else:
            title_icon.setText("🤖")
            title_icon.setStyleSheet("font-size: 16px;")
        header.addWidget(title_icon)

        title = QLabel("DARKI")
        title.setStyleSheet("""
            color: #f8fafc;
            font-size: 13px;
            font-weight: 700;
            font-family: 'Segoe UI', -apple-system, BlinkMacSystemFont, sans-serif;
            letter-spacing: 0.8px;
        """)
        header.addWidget(title)

        status_dot = QLabel("●")
        status_dot.setStyleSheet("color: #06b6d4; font-size: 8px; margin-left: 1px;")
        header.addWidget(status_dot)

        header.addStretch()

        # Expand to full web chat button
        expand_btn = QPushButton("⛶")
        expand_btn.setToolTip("Open full web dashboard")
        expand_btn.setFixedSize(24, 24)
        expand_btn.setStyleSheet("""
            QPushButton {
                background: transparent;
                border: none;
                color: #94a3b8;
                font-size: 13px;
                border-radius: 4px;
            }
            QPushButton:hover {
                background: rgba(255, 255, 255, 0.12);
                color: #f8fafc;
            }
        """)
        expand_btn.clicked.connect(self.open_full_chat.emit)
        header.addWidget(expand_btn)

        # Cancel / Hide popup button (✕)
        close_btn = QPushButton("✕")
        close_btn.setToolTip("Hide popup (runs in background)")
        close_btn.setFixedSize(24, 24)
        close_btn.setStyleSheet("""
            QPushButton {
                background: transparent;
                border: none;
                color: #94a3b8;
                font-size: 12px;
                border-radius: 4px;
            }
            QPushButton:hover {
                background: rgba(255, 255, 255, 0.12);
                color: #f8fafc;
            }
        """)
        close_btn.clicked.connect(self.hide)
        header.addWidget(close_btn)

        # Switch Off / Exit DARKI completely button (⏻)
        power_btn = QPushButton("⏻")
        power_btn.setToolTip("Switch Off / Exit DARKI completely")
        power_btn.setFixedSize(24, 24)
        power_btn.setStyleSheet("""
            QPushButton {
                background: transparent;
                border: none;
                color: #ef4444;
                font-size: 13px;
                font-weight: bold;
                border-radius: 4px;
            }
            QPushButton:hover {
                background: rgba(239, 68, 68, 0.25);
                color: #ff6b6b;
            }
        """)
        power_btn.clicked.connect(self._on_power_off)
        header.addWidget(power_btn)

        card_layout.addLayout(header)

        # Chat scroll area (native futuristic chat bubbles matching reference image)
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.setStyleSheet("""
            QScrollArea {
                background: transparent;
                border: none;
            }
            QScrollBar:vertical {
                background: transparent;
                width: 4px;
                margin: 0px;
            }
            QScrollBar::handle:vertical {
                background: rgba(255, 255, 255, 0.18);
                border-radius: 2px;
                min-height: 20px;
            }
            QScrollBar::handle:vertical:hover {
                background: rgba(255, 255, 255, 0.35);
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
                height: 0px;
            }
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
                background: none;
            }
        """)

        self.scroll_container = QWidget()
        self.scroll_container.setStyleSheet("background: transparent;")
        self.scroll_layout = QVBoxLayout(self.scroll_container)
        self.scroll_layout.setContentsMargins(0, 4, 0, 4)
        self.scroll_layout.setSpacing(12)
        self.scroll_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.scroll_area.setWidget(self.scroll_container)

        card_layout.addWidget(self.scroll_area)

        # Quick reply pills / interactive options container (for HYBRID form-filling & clarifications)
        self.options_container = QWidget()
        self.options_layout = QHBoxLayout(self.options_container)
        self.options_layout.setContentsMargins(4, 2, 4, 4)
        self.options_layout.setSpacing(6)
        self.options_container.setVisible(False)
        card_layout.addWidget(self.options_container)

        # Input Box Card (Spacious futuristic container matching reference)
        self.input_card = QFrame()
        self.input_card.setObjectName("InputCard")
        self.input_card.setStyleSheet("""
            QFrame#InputCard {
                background: rgba(255, 255, 255, 0.06);
                border: 1px solid rgba(255, 255, 255, 0.14);
                border-radius: 18px;
            }
            QFrame#InputCard:focus-within {
                background: rgba(255, 255, 255, 0.09);
                border: 1px solid rgba(168, 85, 247, 0.6);
            }
        """)
        ic_layout = QVBoxLayout(self.input_card)
        ic_layout.setContentsMargins(12, 8, 10, 8)
        ic_layout.setSpacing(6)

        self.input_field = QLineEdit()
        self.input_field.setPlaceholderText("Ask me anything...")
        self.input_field.setStyleSheet("""
            QLineEdit {
                background: transparent;
                border: none;
                color: #f8fafc;
                font-size: 13px;
                font-family: 'Segoe UI', -apple-system, BlinkMacSystemFont, sans-serif;
                padding: 4px 0px;
            }
        """)
        self.input_field.returnPressed.connect(self._on_send)
        ic_layout.addWidget(self.input_field)

        # Bottom toolbar row inside input card
        bot_bar = QHBoxLayout()
        bot_bar.setContentsMargins(0, 0, 0, 0)
        bot_bar.setSpacing(6)

        # File attach button
        self.attach_btn = QPushButton("📎")
        self.attach_btn.setToolTip("Attach file or image")
        self.attach_btn.setFixedSize(22, 22)
        self.attach_btn.setStyleSheet("""
            QPushButton {
                background: transparent;
                border: none;
                color: #94a3b8;
                font-size: 12px;
                border-radius: 4px;
            }
            QPushButton:hover {
                color: #ffffff;
                background: rgba(255, 255, 255, 0.1);
            }
        """)
        self.attach_btn.clicked.connect(self._on_attach_file)
        bot_bar.addWidget(self.attach_btn)

        # EXP tools badge
        self.exp_btn = QPushButton("EXP")
        self.exp_btn.setToolTip("Expert Tools / Agent Execution")
        self.exp_btn.setFixedSize(28, 18)
        self.exp_btn.setStyleSheet("""
            QPushButton {
                background: rgba(255, 255, 255, 0.08);
                border: 1px solid rgba(255, 255, 255, 0.12);
                border-radius: 4px;
                color: #94a3b8;
                font-size: 8px;
                font-weight: 700;
            }
            QPushButton:hover {
                color: #ffffff;
                border-color: rgba(168, 85, 247, 0.5);
            }
        """)
        bot_bar.addWidget(self.exp_btn)

        # Emoji button
        self.emoji_btn = QPushButton("😊")
        self.emoji_btn.setToolTip("Insert emoji")
        self.emoji_btn.setFixedSize(22, 22)
        self.emoji_btn.setStyleSheet("""
            QPushButton {
                background: transparent;
                border: none;
                font-size: 12px;
                border-radius: 4px;
            }
            QPushButton:hover {
                background: rgba(255, 255, 255, 0.1);
            }
        """)
        self.emoji_btn.clicked.connect(lambda: self.input_field.insert("😊"))
        bot_bar.addWidget(self.emoji_btn)

        # Voice sound toggle button
        self.tts_btn = QPushButton("🔊")
        self.tts_btn.setToolTip("Toggle Speech Output")
        self.tts_btn.setFixedSize(22, 22)
        self.tts_btn.setStyleSheet("""
            QPushButton {
                background: transparent;
                border: none;
                font-size: 12px;
                border-radius: 4px;
            }
            QPushButton:hover {
                background: rgba(255, 255, 255, 0.1);
            }
        """)
        bot_bar.addWidget(self.tts_btn)

        bot_bar.addStretch()

        # Mic button
        self.mic_btn = QPushButton("🎙️")
        self.mic_btn.setToolTip("Click to speak with DARKI (or use Alt+Space)")
        self.mic_btn.setFixedSize(28, 28)
        self.mic_btn.setStyleSheet("""
            QPushButton {
                background: transparent;
                border: none;
                border-radius: 14px;
                font-size: 14px;
                color: #cbd5e1;
            }
            QPushButton:hover {
                background: rgba(255, 255, 255, 0.15);
                color: #ffffff;
            }
        """)
        self.mic_btn.clicked.connect(self.trigger_voice.emit)
        bot_bar.addWidget(self.mic_btn)

        # Send button (Purple circular gradient with white arrow ➤ matching reference)
        self.send_btn = QPushButton("➤")
        self.send_btn.setToolTip("Send message")
        self.send_btn.setFixedSize(30, 30)
        self.send_btn.setStyleSheet("""
            QPushButton {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                    stop:0 #a855f7, stop:1 #7c3aed);
                border: none;
                border-radius: 15px;
                color: white;
                font-size: 13px;
                font-weight: bold;
            }
            QPushButton:hover {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                    stop:0 #c084fc, stop:1 #9333ea);
            }
            QPushButton:pressed {
                background: #6b21a8;
            }
            QPushButton:disabled {
                background: rgba(168, 85, 247, 0.25);
                color: rgba(255, 255, 255, 0.4);
            }
        """)
        self.send_btn.clicked.connect(self._on_send)
        bot_bar.addWidget(self.send_btn)

        # Cancel / Kill-switch button (visible when a task is running)
        self.cancel_btn = QPushButton("🛑")
        self.cancel_btn.setToolTip("Cancel running task (Emergency Kill-Switch)")
        self.cancel_btn.setFixedSize(30, 30)
        self.cancel_btn.setStyleSheet("""
            QPushButton {
                background: rgba(239, 68, 68, 0.25);
                border: 1px solid rgba(239, 68, 68, 0.5);
                border-radius: 15px;
                color: #fca5a5;
                font-size: 12px;
                font-weight: bold;
            }
            QPushButton:hover {
                background: rgba(239, 68, 68, 0.45);
            }
        """)
        self.cancel_btn.clicked.connect(self._on_cancel)
        self.cancel_btn.setVisible(False)
        bot_bar.addWidget(self.cancel_btn)

        ic_layout.addLayout(bot_bar)
        card_layout.addWidget(self.input_card)

        # Subtle size grip overlay at the bottom right
        grip_layout = QHBoxLayout()
        grip_layout.setContentsMargins(0, 0, 0, 0)
        grip_layout.addStretch()
        self.size_grip = QSizeGrip(self)
        self.size_grip.setStyleSheet("background: transparent;")
        grip_layout.addWidget(self.size_grip)
        card_layout.addLayout(grip_layout)

        main_layout.addWidget(self.card)

        # Glowing drop shadow effect
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(35)
        shadow.setColor(QColor(168, 85, 247, 50))
        shadow.setOffset(0, 6)
        self.card.setGraphicsEffect(shadow)
        self.card.installEventFilter(self)
        self.card.setMouseTracking(True)

    def _on_attach_file(self):
        """Open file dialog to attach a file or image path into chat input."""
        try:
            from PyQt6.QtWidgets import QFileDialog
            path, _ = QFileDialog.getOpenFileName(self, "Attach file or image to DARKI", "", "All Files (*.*)")
            if path:
                if path.lower().endswith(('.png', '.jpg', '.jpeg', '.webp')):
                    self.input_field.setText(f"/image {path}")
                else:
                    cur = self.input_field.text().strip()
                    self.input_field.setText(f"{cur} [File: {path}]".strip())
                self.input_field.setFocus()
        except Exception:
            pass

    def load_recent_history(self):
        """Fetch recent conversation turns from server to keep popup and full window in sync."""
        def _fetch():
            try:
                resp = requests.get(f"{API_BASE}/api/history?limit=15", timeout=2)
                if resp.status_code == 200:
                    data = resp.json()
                    history = data.get("history", [])
                    if history and not self.chat_history:
                        formatted = []
                        for entry in history[-15:]:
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
                                import time
                                time_str = time.strftime("%H:%M")

                            if content:
                                formatted.append({
                                    "sender": role,
                                    "text": content,
                                    "time": time_str
                                })
                        if formatted:
                            self.chat_history = formatted
                            QTimer.singleShot(0, self._update_chat_display)
            except Exception:
                pass
        threading.Thread(target=_fetch, daemon=True).start()

    def _on_send(self):
        import time
        text = self.input_field.text().strip()
        if text:
            self.input_field.clear()
            self.chat_history.append({"sender": "user", "text": text, "time": time.strftime("%H:%M")})
            self._update_chat_display()
            self.send_message.emit(text)

    def _on_power_off(self):
        """Completely close and shut down DARKI application."""
        import os
        from PyQt6.QtWidgets import QApplication
        app = QApplication.instance()
        if app:
            app.quit()
        os._exit(0)

    def _on_cancel(self):
        """Send task cancellation kill-switch to server."""
        try:
            requests.post(f"{API_BASE}/api/task/cancel", timeout=2)
        except Exception:
            pass
        self.cancel_task.emit()
        self.set_response("🛑 Task cancelled immediately.")
        self.set_loading(False)

    def set_response(self, text: str, options: Optional[list] = None):
        """Display response text and optional interactive choice pills."""
        import time
        clean = text.replace("**", "").replace("`", "")
        # Remove any lingering loading indicator
        if self.chat_history and self.chat_history[-1].get("is_loading"):
            self.chat_history.pop()
        self.chat_history.append({"sender": "bot", "text": clean, "time": time.strftime("%H:%M")})
        self._update_chat_display()

        # Update interactive option buttons (HYBRID mode)
        while self.options_layout.count():
            item = self.options_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        if options:
            for opt in options:
                label = opt.get("label") or opt.get("value") or ""
                val = opt.get("value") or label
                btn = QPushButton(label)
                btn.setStyleSheet("""
                    QPushButton {
                        background: rgba(59, 130, 246, 0.25);
                        border: 1px solid rgba(59, 130, 246, 0.5);
                        border-radius: 12px;
                        color: #93c5fd;
                        font-size: 11px;
                        font-weight: 600;
                        padding: 4px 10px;
                    }
                    QPushButton:hover {
                        background: rgba(59, 130, 246, 0.5);
                        color: #ffffff;
                    }
                """)
                btn.clicked.connect(lambda checked=False, v=val: self._on_option_clicked(v))
                self.options_layout.addWidget(btn)
            self.options_container.setVisible(True)
        else:
            self.options_container.setVisible(False)

    def _on_option_clicked(self, value: str):
        """Handles click on an interactive option pill."""
        import time
        self.options_container.setVisible(False)
        self.chat_history.append({"sender": "user", "text": value, "time": time.strftime("%H:%M")})
        self._update_chat_display()
        self.send_message.emit(value)

    def set_loading(self, loading: bool):
        if loading:
            self.chat_history.append({"sender": "bot", "text": "", "is_loading": True, "time": ""})
            self._update_chat_display()
            self.input_field.setEnabled(False)
            self.send_btn.setEnabled(False)
            self.send_btn.setVisible(False)
            self.cancel_btn.setVisible(True)
        else:
            if self.chat_history and self.chat_history[-1].get("is_loading"):
                self.chat_history.pop()
            self._update_chat_display()
            self.input_field.setEnabled(True)
            self.send_btn.setEnabled(True)
            self.send_btn.setVisible(True)
            self.cancel_btn.setVisible(False)
            self.input_field.setFocus()

    def _update_chat_display(self):
        import time

        # Clear existing rows from scroll layout
        while self.scroll_layout.count():
            item = self.scroll_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
            elif item.layout():
                sub = item.layout()
                while sub.count():
                    sub_item = sub.takeAt(0)
                    if sub_item.widget():
                        sub_item.widget().deleteLater()

        if not self.chat_history:
            return

        # 1. Date header badge (Today) centered exactly as in reference image
        date_row = QHBoxLayout()
        date_row.setContentsMargins(0, 4, 0, 8)
        date_lbl = QLabel("Today")
        date_lbl.setStyleSheet("""
            background: rgba(255, 255, 255, 0.08);
            color: #94a3b8;
            font-size: 11px;
            font-weight: 600;
            padding: 3px 12px;
            border-radius: 10px;
            font-family: 'Segoe UI', -apple-system, BlinkMacSystemFont, sans-serif;
        """)
        date_row.addStretch()
        date_row.addWidget(date_lbl)
        date_row.addStretch()
        self.scroll_layout.addLayout(date_row)

        max_bubble_w = max(200, int((self.width() - 40) * 0.78))

        # 2. Add message bubbles
        for msg in self.chat_history:
            sender = msg.get("sender", "bot")
            text_val = msg.get("text", "")
            timestamp = msg.get("time") or time.strftime("%H:%M")
            is_loading = msg.get("is_loading", False)

            if is_loading:
                # Left-aligned animated typing indicator with avatar
                row = QHBoxLayout()
                row.setContentsMargins(4, 2, 4, 2)
                row.setSpacing(8)

                bot_av = QLabel("🤖")
                bot_av.setFixedSize(24, 24)
                bot_av.setAlignment(Qt.AlignmentFlag.AlignCenter)
                bot_av.setStyleSheet("font-size: 13px; background: rgba(255, 255, 255, 0.08); border-radius: 12px;")
                row.addWidget(bot_av, 0, Qt.AlignmentFlag.AlignBottom)

                bubble = QFrame()
                bubble.setObjectName("TypingBubble")
                bubble.setStyleSheet("""
                    QFrame#TypingBubble {
                        background-color: rgba(40, 47, 62, 0.85);
                        border: 1px solid rgba(255, 255, 255, 0.15);
                        border-radius: 16px;
                    }
                """)
                bl = QHBoxLayout(bubble)
                bl.setContentsMargins(14, 8, 14, 8)
                dots = QLabel("●  ●  ●")
                dots.setStyleSheet("background: transparent; color: #c084fc; font-size: 9px; font-weight: bold;")
                bl.addWidget(dots)

                row.addWidget(bubble)
                row.addStretch(1)
                self.scroll_layout.addLayout(row)

            elif sender == "user":
                # Right-aligned user bubble with glowing vibrant gradient matching reference image
                row = QHBoxLayout()
                row.setContentsMargins(4, 3, 4, 3)
                row.setSpacing(0)
                row.addStretch(1)

                bubble = QFrame()
                bubble.setObjectName("UserBubble")
                bubble.setMaximumWidth(max_bubble_w)
                bubble.setStyleSheet("""
                    QFrame#UserBubble {
                        background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                            stop:0 #d946ef, stop:0.5 #8b5cf6, stop:1 #06b6d4);
                        border: 1px solid rgba(255, 255, 255, 0.40);
                        border-radius: 16px;
                        border-bottom-right-radius: 4px;
                    }
                """)
                bl = QVBoxLayout(bubble)
                bl.setContentsMargins(12, 8, 12, 6)
                bl.setSpacing(2)

                txt = QLabel(text_val)
                txt.setWordWrap(True)
                txt.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                txt.setStyleSheet("""
                    background: transparent;
                    color: #ffffff;
                    font-size: 13px;
                    font-weight: 500;
                    font-family: 'Segoe UI', -apple-system, BlinkMacSystemFont, sans-serif;
                    line-height: 1.35;
                """)
                bl.addWidget(txt)

                t_row = QHBoxLayout()
                t_row.setContentsMargins(0, 0, 0, 0)
                t_row.addStretch()
                time_lbl = QLabel(f"{timestamp} ✓✓")
                time_lbl.setStyleSheet("background: transparent; color: rgba(255, 255, 255, 0.85); font-size: 10px; font-family: 'Segoe UI', sans-serif;")
                t_row.addWidget(time_lbl)
                bl.addLayout(t_row)

                row.addWidget(bubble)
                self.scroll_layout.addLayout(row)

            else:
                # Left-aligned assistant bubble with avatar and frosted pill matching reference image
                row = QHBoxLayout()
                row.setContentsMargins(4, 3, 4, 3)
                row.setSpacing(8)

                bot_av = QLabel()
                logo_path = Path(__file__).resolve().parent / "static" / "logo.png"
                if logo_path.exists():
                    pix = QPixmap(str(logo_path)).scaled(24, 24, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                    bot_av.setPixmap(pix)
                else:
                    bot_av.setText("🤖")
                    bot_av.setStyleSheet("font-size: 13px; background: rgba(255, 255, 255, 0.08); border-radius: 12px;")
                bot_av.setFixedSize(24, 24)
                bot_av.setAlignment(Qt.AlignmentFlag.AlignCenter)
                row.addWidget(bot_av, 0, Qt.AlignmentFlag.AlignBottom)

                bubble = QFrame()
                bubble.setObjectName("BotBubble")
                bubble.setMaximumWidth(max_bubble_w)
                bubble.setStyleSheet("""
                    QFrame#BotBubble {
                        background-color: rgba(40, 47, 62, 0.85);
                        border: 1px solid rgba(255, 255, 255, 0.15);
                        border-radius: 16px;
                        border-bottom-left-radius: 4px;
                    }
                """)
                bl = QVBoxLayout(bubble)
                bl.setContentsMargins(12, 8, 12, 6)
                bl.setSpacing(2)

                txt = QLabel(text_val)
                txt.setWordWrap(True)
                txt.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                txt.setStyleSheet("""
                    background: transparent;
                    color: #f1f5f9;
                    font-size: 13px;
                    font-family: 'Segoe UI', -apple-system, BlinkMacSystemFont, sans-serif;
                    line-height: 1.35;
                """)
                bl.addWidget(txt)

                t_row = QHBoxLayout()
                t_row.setContentsMargins(0, 0, 0, 0)
                t_row.addStretch()
                time_lbl = QLabel(timestamp)
                time_lbl.setStyleSheet("background: transparent; color: #94a3b8; font-size: 10px; font-family: 'Segoe UI', sans-serif;")
                t_row.addWidget(time_lbl)
                bl.addLayout(t_row)

                row.addWidget(bubble)
                row.addStretch(1)
                self.scroll_layout.addLayout(row)

        QTimer.singleShot(25, self._scroll_to_bottom)

    def _scroll_to_bottom(self):
        sb = self.scroll_area.verticalScrollBar()
        if sb:
            sb.setValue(sb.maximum())

    def eventFilter(self, obj, event):
        if obj == self.card:
            if event.type() == QEvent.Type.MouseButtonPress:
                if event.button() == Qt.MouseButton.LeftButton:
                    self._drag_pos = event.globalPosition().toPoint()
                    self._start_pos = event.globalPosition().toPoint()
                    self._start_geometry = self.geometry()
                    
                    rect = self.rect()
                    pos = self.mapFromGlobal(event.globalPosition().toPoint())
                    margin = 16
                    
                    on_right = pos.x() >= rect.width() - margin
                    on_bottom = pos.y() >= rect.height() - margin
                    
                    if on_right and on_bottom:
                        wh = self.windowHandle()
                        if wh and hasattr(wh, "startSystemResize"):
                            if wh.startSystemResize(Qt.Edge.RightEdge | Qt.Edge.BottomEdge):
                                return True
                        self._resize_direction = "both"
                        return True
                    elif on_right:
                        wh = self.windowHandle()
                        if wh and hasattr(wh, "startSystemResize"):
                            if wh.startSystemResize(Qt.Edge.RightEdge):
                                return True
                        self._resize_direction = "right"
                        return True
                    elif on_bottom:
                        wh = self.windowHandle()
                        if wh and hasattr(wh, "startSystemResize"):
                            if wh.startSystemResize(Qt.Edge.BottomEdge):
                                return True
                        self._resize_direction = "bottom"
                        return True
                    else:
                        # Allow dragging to move only from the top header area
                        if pos.y() <= 48:
                            # Native OS system move: delegates to Windows DWM for buttery smooth 120Hz/60Hz movement
                            wh = self.windowHandle()
                            if wh and hasattr(wh, "startSystemMove"):
                                if wh.startSystemMove():
                                    return True
                            self._resize_direction = "move"
                            return True
                        else:
                            self._resize_direction = None
            
            elif event.type() == QEvent.Type.MouseMove:
                pos = self.mapFromGlobal(event.globalPosition().toPoint())
                rect = self.rect()
                margin = 16
                
                if not (event.buttons() & Qt.MouseButton.LeftButton):
                    on_right = pos.x() >= rect.width() - margin
                    on_bottom = pos.y() >= rect.height() - margin
                    if on_right and on_bottom:
                        self.card.setCursor(Qt.CursorShape.SizeFDiagCursor)
                    elif on_right:
                        self.card.setCursor(Qt.CursorShape.SizeHorCursor)
                    elif on_bottom:
                        self.card.setCursor(Qt.CursorShape.SizeVerCursor)
                    else:
                        self.card.setCursor(Qt.CursorShape.ArrowCursor)
                else:
                    if hasattr(self, "_resize_direction") and self._resize_direction:
                        global_pos = event.globalPosition().toPoint()
                        if self._resize_direction == "move":
                            delta = global_pos - self._drag_pos
                            self.move(self.pos() + delta)
                            self._drag_pos = global_pos
                        else:
                            delta = global_pos - self._start_pos
                            new_w = self._start_geometry.width()
                            new_h = self._start_geometry.height()
                            if self._resize_direction in ("right", "both"):
                                new_w = max(self.minimumWidth(), new_w + delta.x())
                            if self._resize_direction in ("bottom", "both"):
                                new_h = max(self.minimumHeight(), new_h + delta.y())
                            self.setGeometry(self._start_geometry.x(), self._start_geometry.y(), new_w, new_h)
                        return True
        return super().eventFilter(obj, event)


# ============================================================
# Winget Installation Worker and App Fallback Wizard Dialogs
# ============================================================

class WingetInstallWorker(QThread):
    finished = pyqtSignal(bool, str) # success, message

    def __init__(self, app_id: str):
        super().__init__()
        self.app_id = app_id

    def run(self):
        try:
            resp = requests.post(
                f"{API_BASE}/api/system/install_app",
                json={"app_id": self.app_id},
                timeout=190
            )
            if resp.status_code == 200:
                self.finished.emit(True, "Installation complete.")
            else:
                self.finished.emit(False, f"Failed with status code: {resp.status_code}")
        except Exception as e:
            self.finished.emit(False, str(e))


class AppFallbackWizard(QDialog):
    """Interactive multi-step questionnaire dialog for missing applications."""
    
    CHOICE_INSTALL = "install"
    CHOICE_ALTERNATIVE = "alternative"
    CHOICE_STORE = "store"
    CHOICE_FALLBACK = "fallback"
    CHOICE_CANCEL = "cancel"

    def __init__(self, app_name: str, winget_id: Optional[str] = None, web_fallback: Optional[str] = None, store_query: Optional[str] = None, parent=None):
        super().__init__(parent)
        self.app_name = app_name
        self.winget_id = winget_id
        self.web_fallback = web_fallback
        self.store_query = store_query or app_name
        
        self.choice = self.CHOICE_CANCEL
        
        self.setWindowTitle("DARKI — Application Missing")
        self.setWindowFlags(Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Dialog)
        
        self._setup_ui()
        self._go_to_step(0)

    def _setup_ui(self):
        self.setMinimumSize(480, 280)
        self.resize(480, 280)
        self.setStyleSheet("""
            QDialog {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #1e293b, stop:1 #0f172a);
                border: 1px solid rgba(255, 255, 255, 0.1);
                border-radius: 12px;
            }
            QLabel {
                color: #e2e8f0;
            }
        """)
        
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(20, 16, 20, 16)
        self.layout.setSpacing(12)
        
        # Header/Title
        self.title_label = QLabel()
        self.title_label.setStyleSheet("font-size: 15px; font-weight: 700; color: #f59e0b;")
        self.layout.addWidget(self.title_label)
        
        # Description
        self.desc_label = QLabel()
        self.desc_label.setWordWrap(True)
        self.desc_label.setStyleSheet("color: #cbd5e1; font-size: 13px; line-height: 1.4;")
        self.layout.addWidget(self.desc_label)
        
        # Progress Bar (for installation step)
        from PyQt6.QtWidgets import QProgressBar
        self.progress_bar = QProgressBar()
        self.progress_bar.setStyleSheet("""
            QProgressBar {
                background: rgba(0, 0, 0, 0.3);
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 6px;
                text-align: center;
                color: #e2e8f0;
                height: 18px;
            }
            QProgressBar::chunk {
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #3b82f6, stop:1 #10b981);
                border-radius: 5px;
            }
        """)
        self.progress_bar.setVisible(False)
        self.layout.addWidget(self.progress_bar)
        
        self.layout.addStretch()
        
        # Buttons layout
        self.btn_row = QHBoxLayout()
        self.btn_row.setSpacing(10)
        self.layout.addLayout(self.btn_row)

    def _clear_buttons(self):
        while self.btn_row.count():
            item = self.btn_row.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()

    def _create_btn(self, text: str, is_accent: bool = False, is_danger: bool = False) -> QPushButton:
        btn = QPushButton(text)
        if is_accent:
            style = """
                QPushButton {
                    background: rgba(16, 185, 129, 0.2);
                    border: 1px solid rgba(16, 185, 129, 0.4);
                    border-radius: 8px;
                    color: #10b981;
                    font-size: 13px;
                    font-weight: 600;
                    padding: 8px 16px;
                }
                QPushButton:hover { background: rgba(16, 185, 129, 0.35); }
            """
        elif is_danger:
            style = """
                QPushButton {
                    background: rgba(239, 68, 68, 0.15);
                    border: 1px solid rgba(239, 68, 68, 0.3);
                    border-radius: 8px;
                    color: #ef4444;
                    font-size: 13px;
                    font-weight: 600;
                    padding: 8px 16px;
                }
                QPushButton:hover { background: rgba(239, 68, 68, 0.3); }
            """
        else:
            style = """
                QPushButton {
                    background: rgba(255, 255, 255, 0.05);
                    border: 1px solid rgba(255, 255, 255, 0.1);
                    border-radius: 8px;
                    color: #cbd5e1;
                    font-size: 13px;
                    padding: 8px 16px;
                }
                QPushButton:hover { background: rgba(255, 255, 255, 0.12); color: #f8fafc; }
            """
        btn.setStyleSheet(style)
        return btn

    def _go_to_step(self, step: int):
        self._clear_buttons()
        self.progress_bar.setVisible(False)
        
        # Step 0: Check Download / winget
        if step == 0:
            self.title_label.setText(f"⚠️ Application Missing: {self.app_name}")
            if self.winget_id:
                self.desc_label.setText(f"The application '{self.app_name}' is not installed on your laptop.\n\nWould you like DARKI to attempt to download and install it automatically?")
                
                yes_btn = self._create_btn("✓ Yes, Download & Install", is_accent=True)
                yes_btn.clicked.connect(self._start_install)
                self.btn_row.addWidget(yes_btn)
                
                no_btn = self._create_btn("✕ No, Next Option")
                no_btn.clicked.connect(lambda: self._go_to_step(2)) # Skip to calendar/alternative
                self.btn_row.addWidget(no_btn)
            else:
                self.desc_label.setText(f"The application '{self.app_name}' is not installed on your laptop and does not have an automatic installer.\n\nLet's check alternative fallback options.")
                
                next_btn = self._create_btn("✓ Check Alternatives", is_accent=True)
                next_btn.clicked.connect(lambda: self._go_to_step(2))
                self.btn_row.addWidget(next_btn)
                
            cancel_btn = self._create_btn("✕ Cancel", is_danger=True)
            cancel_btn.clicked.connect(self.reject)
            self.btn_row.addWidget(cancel_btn)

        # Step 1: Installing (loading state)
        elif step == 1:
            self.title_label.setText(f"⚙️ Installing {self.app_name}...")
            self.desc_label.setText(f"Please wait. DARKI is downloading and installing '{self.app_name}' via winget...")
            self.progress_bar.setVisible(True)
            self.progress_bar.setRange(0, 0) # Marquee animation
            
            cancel_btn = self._create_btn("✕ Cancel (Running in background)")
            cancel_btn.setEnabled(False)
            self.btn_row.addWidget(cancel_btn)

        # Step 2: Use Web / Alternative Fallback
        elif step == 2:
            self.title_label.setText("🔄 Option 2: Use Alternative Fallback")
            if self.web_fallback:
                self.desc_label.setText(f"Would you like to open and use the web/alternative version of '{self.app_name}' instead?\n\nTarget URL: {self.web_fallback}")
            else:
                self.desc_label.setText(f"Would you like to use the default system alternative or local calendar file fallback?")
                
            yes_btn = self._create_btn("✓ Yes, Use Alternative", is_accent=True)
            yes_btn.clicked.connect(self._select_alternative)
            self.btn_row.addWidget(yes_btn)
            
            no_btn = self._create_btn("✕ No, Next Option")
            no_btn.clicked.connect(lambda: self._go_to_step(3))
            self.btn_row.addWidget(no_btn)
            
            cancel_btn = self._create_btn("✕ Cancel", is_danger=True)
            cancel_btn.clicked.connect(self.reject)
            self.btn_row.addWidget(cancel_btn)

        # Step 3: Search Microsoft Store
        elif step == 3:
            self.title_label.setText("🛍️ Option 3: Search Microsoft Store")
            self.desc_label.setText(f"Would you like to open the Microsoft Store to search for and download '{self.app_name}'?")
            
            yes_btn = self._create_btn("✓ Yes, Open Microsoft Store", is_accent=True)
            yes_btn.clicked.connect(self._select_store)
            self.btn_row.addWidget(yes_btn)
            
            no_btn = self._create_btn("✕ No, Next Option")
            no_btn.clicked.connect(lambda: self._go_to_step(4))
            self.btn_row.addWidget(no_btn)
            
            cancel_btn = self._create_btn("✕ Cancel", is_danger=True)
            cancel_btn.clicked.connect(self.reject)
            self.btn_row.addWidget(cancel_btn)

        # Step 4: Run default local fallback
        elif step == 4:
            self.title_label.setText("💻 Option 4: Local System Fallback")
            self.desc_label.setText(f"Would you like to run the default local fallback option? (e.g. native Windows notification box or basic shell/browser actions)")
            
            yes_btn = self._create_btn("✓ Yes, Run Fallback", is_accent=True)
            yes_btn.clicked.connect(self._select_fallback)
            self.btn_row.addWidget(yes_btn)
            
            cancel_btn = self._create_btn("✕ No, Cancel", is_danger=True)
            cancel_btn.clicked.connect(self.reject)
            self.btn_row.addWidget(cancel_btn)

    def _start_install(self):
        self._go_to_step(1)
        self.worker = WingetInstallWorker(self.winget_id)
        self.worker.finished.connect(self._on_install_finished)
        self.worker.start()

    def _on_install_finished(self, success: bool, message: str):
        if success:
            self.choice = self.CHOICE_INSTALL
            self.accept()
        else:
            from PyQt6.QtWidgets import QMessageBox
            QMessageBox.warning(self, "Installation Failed", f"Could not install application automatically:\n{message}\n\nMoving to fallback options.")
            self._go_to_step(2)

    def _select_alternative(self):
        self.choice = self.CHOICE_ALTERNATIVE
        self.accept()

    def _select_store(self):
        self.choice = self.CHOICE_STORE
        self.accept()

    def _select_fallback(self):
        self.choice = self.CHOICE_FALLBACK
        self.accept()


# ============================================================
# Review & Proceed Dialog
# ============================================================
class ReviewDialog(QDialog):
    """Modal popup showing a drafted action for user review."""

    def __init__(self, title: str, content: str, action_label: str = "Approve & Send", action_type: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("DARKI — Review Required")
        self.setWindowFlags(
            Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Dialog
        )
        self.action_type = action_type
        self._approved = False
        self._setup_ui(title, content, action_label)

    def _setup_ui(self, title: str, content: str, action_label: str):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)

        # Title
        title_label = QLabel(f"⚠️ {title}")
        title_label.setStyleSheet("font-size: 15px; font-weight: 700; color: #f59e0b;")
        layout.addWidget(title_label)

        # Target Platform/Destination Indicator
        target_platform = "Local System"
        if self.action_type == "email":
            target_platform = "Microsoft Outlook"
            try:
                from orchestra.tools.system_executor import check_app_installation_status
                status = check_app_installation_status("outlook")
                if not status.get("installed"):
                    target_platform = "Default System Mail Client (mailto link)"
            except Exception:
                pass
        elif self.action_type == "meeting_schedule":
            target_platform = "Default Calendar App (.ics file)"
            try:
                from orchestra.tools.system_executor import check_app_installation_status
                status = check_app_installation_status("outlook")
                if status.get("installed"):
                    target_platform = "Microsoft Outlook Calendar"
            except Exception:
                pass
        elif self.action_type == "reminder_set":
            target_platform = "Windows Task Scheduler (local popup alert)"
            try:
                from orchestra.tools.system_executor import check_app_installation_status
                status = check_app_installation_status("outlook")
                if status.get("installed"):
                    target_platform = "Microsoft Outlook Tasks"
            except Exception:
                pass
        elif self.action_type == "terminal":
            target_platform = "Local System Command (CMD/PowerShell)"
        elif self.action_type == "sandbox":
            target_platform = "Python Code Sandbox"
        elif self.action_type == "file_delete":
            target_platform = "Local File System"

        target_label = QLabel(f"Destination: {target_platform}")
        target_label.setStyleSheet("font-size: 11px; font-weight: 600; color: #94a3b8; background: rgba(255, 255, 255, 0.05); padding: 4px 8px; border-radius: 4px;")
        layout.addWidget(target_label)

        # Content area (editable so user can modify)
        # Content area (starts as read-only, editable via Edit button)
        self.content_edit = QTextEdit()
        self.content_edit.setPlainText(content)
        self.content_edit.setReadOnly(True)
        self.content_edit.setStyleSheet("""
            QTextEdit {
                background: rgba(0, 0, 0, 0.3);
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 10px;
                color: #e2e8f0;
                font-size: 12px;
                padding: 10px;
            }
        """)
        layout.addWidget(self.content_edit)

        # SMTP Setup UI if action is Email
        if self.action_type == "email":
            from orchestra.config import settings
            smtp_configured = bool(settings.smtp_server and settings.smtp_email and settings.smtp_password)

            # SMTP Container Widget
            self.smtp_widget = QWidget()
            smtp_layout = QVBoxLayout(self.smtp_widget)
            smtp_layout.setContentsMargins(0, 0, 0, 0)
            smtp_layout.setSpacing(6)

            # Subtitle/Warning
            warning_label = QLabel()
            if not smtp_configured:
                warning_label.setText("⚠️ Outlook New detected. SMTP settings required for background emailing:")
                warning_label.setStyleSheet("color: #f59e0b; font-size: 11px; font-weight: bold;")
            else:
                warning_label.setText("SMTP settings configured. Using background SMTP sending:")
                warning_label.setStyleSheet("color: #10b981; font-size: 11px;")
            smtp_layout.addWidget(warning_label)

            # Grid of inputs
            grid = QGridLayout()
            grid.setSpacing(6)

            grid.addWidget(QLabel("SMTP Server:"), 0, 0)
            self.smtp_server_input = QLineEdit(settings.smtp_server or "smtp.gmail.com")
            grid.addWidget(self.smtp_server_input, 0, 1)

            grid.addWidget(QLabel("Port:"), 0, 2)
            self.smtp_port_input = QLineEdit(str(settings.smtp_port or 587))
            grid.addWidget(self.smtp_port_input, 0, 3)

            grid.addWidget(QLabel("Sender Email:"), 1, 0)
            self.smtp_email_input = QLineEdit(settings.smtp_email or "")
            self.smtp_email_input.setPlaceholderText("your_email@gmail.com")
            grid.addWidget(self.smtp_email_input, 1, 1, 1, 3)

            grid.addWidget(QLabel("App Password:"), 2, 0)
            self.smtp_password_input = QLineEdit(settings.smtp_password or "")
            self.smtp_password_input.setEchoMode(QLineEdit.EchoMode.Password)
            self.smtp_password_input.setPlaceholderText("Gmail App Password")
            grid.addWidget(self.smtp_password_input, 2, 1, 1, 3)

            smtp_layout.addLayout(grid)

            # Save checkbox
            self.smtp_save_checkbox = QCheckBox("Save configuration to .env for future use")
            self.smtp_save_checkbox.setChecked(True)
            self.smtp_save_checkbox.setStyleSheet("color: #94a3b8; font-size: 11px;")
            smtp_layout.addWidget(self.smtp_save_checkbox)

            # Styling fields
            field_style = """
                QLineEdit {
                    background: rgba(0, 0, 0, 0.4);
                    border: 1px solid rgba(255, 255, 255, 0.10);
                    border-radius: 6px;
                    color: #e2e8f0;
                    font-size: 11px;
                    padding: 4px;
                }
                QLineEdit:focus {
                    border-color: rgba(59, 130, 246, 0.5);
                }
            """
            self.smtp_server_input.setStyleSheet(field_style)
            self.smtp_port_input.setStyleSheet(field_style)
            self.smtp_email_input.setStyleSheet(field_style)
            self.smtp_password_input.setStyleSheet(field_style)

            # Collapsible button
            self.smtp_toggle_btn = QPushButton("⚙️ SMTP background settings")
            self.smtp_toggle_btn.setCheckable(True)
            self.smtp_toggle_btn.setStyleSheet("""
                QPushButton {
                    background: transparent;
                    border: none;
                    color: #94a3b8;
                    font-size: 11px;
                    text-align: left;
                    padding: 2px 0px;
                }
                QPushButton:hover { color: #f8fafc; }
            """)

            def toggle_smtp(checked):
                self.smtp_widget.setVisible(checked)
                if checked:
                    self.setMinimumSize(480, 520)
                    self.resize(480, 520)
                else:
                    self.setMinimumSize(480, 360)
                    self.resize(480, 360)

            self.smtp_toggle_btn.toggled.connect(toggle_smtp)
            layout.addWidget(self.smtp_toggle_btn)
            layout.addWidget(self.smtp_widget)

            # Default state: if not configured, show expanded, else collapsed
            if not smtp_configured:
                self.smtp_toggle_btn.setChecked(True)
                self.smtp_widget.setVisible(True)
                self.setMinimumSize(480, 520)
                self.resize(480, 520)
            else:
                self.smtp_toggle_btn.setChecked(False)
                self.smtp_widget.setVisible(False)
                self.setMinimumSize(480, 360)
                self.resize(480, 360)
        else:
            self.setMinimumSize(480, 360)
            self.resize(480, 360)

        # Buttons
        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)

        approve_btn = QPushButton(f"✓ {action_label}")
        approve_btn.setStyleSheet("""
            QPushButton {
                background: rgba(16, 185, 129, 0.2);
                border: 1px solid rgba(16, 185, 129, 0.4);
                border-radius: 8px;
                color: #10b981;
                font-size: 13px;
                font-weight: 600;
                padding: 8px 20px;
            }
            QPushButton:hover { background: rgba(16, 185, 129, 0.35); }
        """)
        approve_btn.clicked.connect(self._approve)

        self.edit_btn = QPushButton("📝 Edit")
        self.edit_btn.setStyleSheet("""
            QPushButton {
                background: rgba(59, 130, 246, 0.15);
                border: 1px solid rgba(59, 130, 246, 0.3);
                border-radius: 8px;
                color: #3b82f6;
                font-size: 13px;
                font-weight: 600;
                padding: 8px 20px;
            }
            QPushButton:hover { background: rgba(59, 130, 246, 0.3); }
        """)
        self.edit_btn.clicked.connect(self._toggle_edit)

        reject_btn = QPushButton("✕ Reject")
        reject_btn.setStyleSheet("""
            QPushButton {
                background: rgba(239, 68, 68, 0.15);
                border: 1px solid rgba(239, 68, 68, 0.3);
                border-radius: 8px;
                color: #ef4444;
                font-size: 13px;
                font-weight: 600;
                padding: 8px 20px;
            }
            QPushButton:hover { background: rgba(239, 68, 68, 0.3); }
        """)
        reject_btn.clicked.connect(self.reject)

        btn_row.addStretch()
        btn_row.addWidget(reject_btn)
        btn_row.addWidget(self.edit_btn)
        btn_row.addWidget(approve_btn)
        layout.addLayout(btn_row)

    def _toggle_edit(self):
        is_readonly = self.content_edit.isReadOnly()
        self.content_edit.setReadOnly(not is_readonly)
        if is_readonly:
            # Now editable
            self.content_edit.setStyleSheet("""
                QTextEdit {
                    background: rgba(59, 130, 246, 0.05);
                    border: 1px solid rgba(59, 130, 246, 0.3);
                    border-radius: 10px;
                    color: #f8fafc;
                    font-size: 12px;
                    padding: 10px;
                }
            """)
            self.edit_btn.setText("🔒 Save")
            self.edit_btn.setStyleSheet("""
                QPushButton {
                    background: rgba(16, 185, 129, 0.15);
                    border: 1px solid rgba(16, 185, 129, 0.3);
                    border-radius: 8px;
                    color: #10b981;
                    font-size: 13px;
                    font-weight: 600;
                    padding: 8px 20px;
                }
                QPushButton:hover { background: rgba(16, 185, 129, 0.35); }
            """)
        else:
            # Now locked/saved
            self.content_edit.setStyleSheet("""
                QTextEdit {
                    background: rgba(0, 0, 0, 0.3);
                    border: 1px solid rgba(255, 255, 255, 0.08);
                    border-radius: 10px;
                    color: #e2e8f0;
                    font-size: 12px;
                    padding: 10px;
                }
            """)
            self.edit_btn.setText("📝 Edit")
            self.edit_btn.setStyleSheet("""
                QPushButton {
                    background: rgba(59, 130, 246, 0.15);
                    border: 1px solid rgba(59, 130, 246, 0.3);
                    border-radius: 8px;
                    color: #3b82f6;
                    font-size: 13px;
                    font-weight: 600;
                    padding: 8px 20px;
                }
                QPushButton:hover { background: rgba(59, 130, 246, 0.3); }
            """)

    def _approve(self):
        self._approved = True
        self.accept()

    def was_approved(self) -> bool:
        return self._approved

    def get_edited_content(self) -> str:
        return self.content_edit.toPlainText()

    def get_smtp_details(self) -> dict:
        if self.action_type == "email" and hasattr(self, "smtp_server_input"):
            return {
                "smtp_server": self.smtp_server_input.text().strip(),
                "smtp_port": int(self.smtp_port_input.text().strip()) if self.smtp_port_input.text().strip().isdigit() else 587,
                "smtp_email": self.smtp_email_input.text().strip(),
                "smtp_password": self.smtp_password_input.text().strip(),
                "save_to_env": self.smtp_save_checkbox.isChecked(),
            }
        return {}


# ============================================================
# Main DARKI Floating Widget
# ============================================================
class DarkiFloatingWidget(QWidget):
    """The main floating robot that sits on the desktop."""

    request_full_chat = pyqtSignal()
    request_voice_listen = pyqtSignal()
    speak_requested = pyqtSignal(str)

    def __init__(self):
        super().__init__()

        # Window: frameless, transparent, always-on-top, tool (no taskbar entry)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(200, 280)

        # Multi-monitor & High-DPI screen placement (placed bottom-right of active display)
        cursor_pos = QCursor.pos()
        screen = QApplication.screenAt(cursor_pos) or QApplication.primaryScreen()
        if screen:
            geom = screen.availableGeometry()
            self.move(geom.right() - 210, geom.bottom() - 290)

        # Drag state
        self._drag_pos = None
        self._is_dragging = False

        # UI
        self._setup_ui()

        # Chat popup
        self.chat_popup = ChatBubblePopup()
        self.chat_popup.send_message.connect(self._handle_chat)
        self.chat_popup.open_full_chat.connect(self.request_full_chat.emit)
        self.chat_popup.cancel_task.connect(self._handle_task_cancelled)
        self.chat_popup.trigger_voice.connect(self.request_voice_listen.emit)

        # Start in greeting state (waves and shows the 3D HI! bubble above head)
        self.robot.set_state("greeting")
        
        # Speak startup greeting aloud
        QTimer.singleShot(600, self._speak_startup_greeting)

        # Transition back to idle after 4.5 seconds.
        QTimer.singleShot(4500, lambda: self.robot.set_state("idle"))

    def _speak_startup_greeting(self):
        """Speak executive morning briefing or warm greeting aloud on application launch."""
        def _speak():
            try:
                from orchestra.voice.tts_engine import TTSEngine
                from orchestra.assistant.morning_briefing import MorningBriefing
                from orchestra.config import settings

                tts = TTSEngine(edge_voice=settings.voice_name or "en-US-GuyNeural")
                briefing = MorningBriefing(city="Indore", user_name=settings.user_name or "Suyash")

                if briefing.should_trigger_briefing():
                    script = briefing.generate_briefing_text()
                    briefing.mark_briefing_done()
                    tts.speak_text(script)
                else:
                    tts.speak_text(f"Hi {settings.user_name or 'Suyash'}! DARKI is online and ready.")
            except Exception:
                pass
        import threading
        threading.Thread(target=_speak, daemon=True).start()

    def _handle_task_cancelled(self):
        """Abort background worker thread when user hits the kill-switch."""
        if self._worker and self._worker.isRunning():
            self._worker.terminate()
            self._worker = None
        self.robot.set_state("idle")

    def set_tray_icon(self, tray_icon):
        """Store reference to system tray icon."""
        self._tray_icon = tray_icon

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(5, 5, 5, 0)
        layout.setAlignment(Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignHCenter)

        self.robot = RobotWidget(size=150, parent=self)
        self.robot.setCursor(QCursor(Qt.CursorShape.OpenHandCursor))
        layout.addWidget(self.robot)

    # --- Drag handling ---
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self._is_dragging = False
            self.robot.setCursor(QCursor(Qt.CursorShape.ClosedHandCursor))
            # Cache active screen geometry during drag to prevent hammering screenAt() every frame
            screen = QApplication.screenAt(event.globalPosition().toPoint()) or QApplication.primaryScreen()
            self._cached_screen_geom = screen.availableGeometry() if screen else None
            event.accept()

    def mouseMoveEvent(self, event):
        if self._drag_pos and event.buttons() == Qt.MouseButton.LeftButton:
            new_pos = event.globalPosition().toPoint() - self._drag_pos
            # Clamp widget within active monitor bounds using cached screen geometry
            if hasattr(self, "_cached_screen_geom") and self._cached_screen_geom:
                geom = self._cached_screen_geom
                clamped_x = max(geom.left(), min(new_pos.x(), geom.right() - self.width()))
                clamped_y = max(geom.top(), min(new_pos.y(), geom.bottom() - self.height()))
                self.move(clamped_x, clamped_y)
            else:
                self.move(new_pos)

            self._is_dragging = True
            # Move popup with robot if visible
            if self.chat_popup.isVisible():
                self._position_popup()
            event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.robot.setCursor(QCursor(Qt.CursorShape.OpenHandCursor))
            if not self._is_dragging:
                self._toggle_popup()
            self._drag_pos = None
            self._is_dragging = False
            self._cached_screen_geom = None
            event.accept()

    def _toggle_popup(self):
        if self.chat_popup.isVisible():
            self.chat_popup.hide()
        else:
            if not self.chat_popup.chat_history:
                self.chat_popup.load_recent_history()
            self._position_popup()
            self.chat_popup.show()
            self.chat_popup.raise_()
            self.chat_popup.activateWindow()
            self.chat_popup.input_field.setFocus()

    def activate_popup(self):
        """Called by global hotkey listener to show, raise, and focus the DARKI popup."""
        if not self.chat_popup.chat_history:
            self.chat_popup.load_recent_history()
        self._position_popup()
        if not self.chat_popup.isVisible():
            self.chat_popup.show()
        self.chat_popup.raise_()
        self.chat_popup.activateWindow()
        self.chat_popup.input_field.setFocus()

    def submit_command(self, text: str):
        """Called by live voice session to automatically submit transcribed voice commands."""
        import time
        if not text or not text.strip():
            return
        self._position_popup()
        if not self.chat_popup.isVisible():
            self.chat_popup.show()
        self.chat_popup.chat_history.append({"sender": "user", "text": text, "time": time.strftime("%H:%M")})
        self.chat_popup._update_chat_display()
        self._handle_chat(text)

    def _position_popup(self):
        """Position the popup directly above the robot's head so it feels like the robot is speaking."""
        robot_center = self.geometry().center()
        screen = QApplication.screenAt(robot_center) or QApplication.primaryScreen()
        if not screen:
            self.chat_popup.move(self.pos().x(), self.pos().y() - self.chat_popup.height() + 80)
            return

        geom = screen.availableGeometry()
        popup_w = self.chat_popup.width()
        popup_h = self.chat_popup.height()

        # Preferred position: centered horizontally relative to robot
        popup_x = self.x() + (self.width() - popup_w) // 2

        # The robot sprite sits at the bottom of DarkiFloatingWidget (height 280),
        # with its visible head roughly at self.y() + 168.
        # We position the popup so its bottom rests directly on the robot's head (2px gap).
        robot_head_y = self.y() + 168
        popup_y = robot_head_y - popup_h - 2

        # If popup overflows the top of the monitor, place it below the robot or clamp
        if popup_y < geom.top() + 8:
            if self.y() + self.height() + popup_h <= geom.bottom():
                popup_y = self.y() + self.height() + 6
            else:
                popup_y = geom.top() + 8

        # Clamp horizontally to active screen bounds
        popup_x = max(geom.left() + 10, min(popup_x, geom.right() - popup_w - 10))
        # Clamp vertically to active screen bounds
        popup_y = max(geom.top() + 8, min(popup_y, geom.bottom() - popup_h - 8))

        self.chat_popup.move(popup_x, popup_y)

    # --- Chat handling ---
    def _handle_chat(self, text: str):
        self.robot.set_state("thinking")
        self.chat_popup.set_loading(True)

        self._worker = ChatWorker(text)
        self._worker.finished.connect(self._on_chat_response)
        self._worker.error.connect(self._on_chat_error)
        self._worker.start()

    def _on_chat_response(self, data: dict):
        self.chat_popup.set_loading(False)
        content = data.get("content", "No response.")

        # Check for pending actions that need review
        if content.startswith("PENDING_TERMINAL_COMMAND:"):
            import base64
            parts = content.split(":", 2)
            try:
                command = base64.b64decode(parts[1]).decode("utf-8") if len(parts) > 1 else ""
            except Exception:
                command = parts[1] if len(parts) > 1 else ""
            reasoning = parts[2] if len(parts) > 2 else ""
            self._show_review("Terminal Command", f"Command: {command}\n\nReasoning: {reasoning}", command, "terminal")
            self.robot.set_state("idle")
            return

        if content.startswith("PENDING_SANDBOX_CODE:"):
            import base64
            parts = content.split(":", 2)
            try:
                code = base64.b64decode(parts[1]).decode("utf-8") if len(parts) > 1 else ""
            except Exception:
                code = parts[1] if len(parts) > 1 else ""
            reasoning = parts[2] if len(parts) > 2 else ""
            self._show_review("Python Execution", f"Code:\n{code}\n\nReasoning: {reasoning}", code, "sandbox")
            self.robot.set_state("idle")
            return

        if content.startswith("PENDING_EMAIL_SEND:"):
            parts = content.split(":", 1)[1].split("|", 2)
            to = parts[0] if len(parts) > 0 else ""
            subject = parts[1] if len(parts) > 1 else ""
            body = parts[2] if len(parts) > 2 else ""
            self._show_review("Send Email", f"To: {to}\nSubject: {subject}\n\n{body}", f"{to}|{subject}|{body}", "email")
            self.robot.set_state("idle")
            return

        if content.startswith("PENDING_MEETING_SCHEDULE:"):
            parts = content.split(":", 1)[1].split("|", 4)
            subject = parts[0] if len(parts) > 0 else ""
            date_s = parts[1] if len(parts) > 1 else ""
            time_s = parts[2] if len(parts) > 2 else ""
            duration = parts[3] if len(parts) > 3 else "60"
            body = parts[4] if len(parts) > 4 else ""
            self._show_review("Schedule Meeting", f"Subject: {subject}\nDate: {date_s}\nTime: {time_s}\nDuration: {duration} minutes\n\nBody: {body}", f"{subject}|{date_s}|{time_s}|{duration}|{body}", "meeting_schedule")
            self.robot.set_state("idle")
            return

        if content.startswith("PENDING_REMINDER_SET:"):
            parts = content.split(":", 1)[1].split("|", 2)
            message = parts[0] if len(parts) > 0 else ""
            date_s = parts[1] if len(parts) > 1 else ""
            time_s = parts[2] if len(parts) > 2 else ""
            self._show_review("Set Reminder", f"Message: {message}\nDate: {date_s}\nTime: {time_s}", f"{message}|{date_s}|{time_s}", "reminder_set")
            self.robot.set_state("idle")
            return

        if content.startswith("PENDING_FILE_DELETE:"):
            filepath = content.split(":", 1)[1]
            self._show_review("Delete File", filepath, filepath, "file_delete")
            self.robot.set_state("idle")
            return

        if content.startswith("PENDING_APP_INSTALL:"):
            parts = content.split(":", 3)
            app_to_install = parts[1] if len(parts) > 1 else "Unknown"
            orig_action = parts[2] if len(parts) > 2 else ""
            orig_data_encoded = parts[3] if len(parts) > 3 else ""
            self._show_app_fallback_wizard(app_to_install, orig_action, orig_data_encoded)
            self.robot.set_state("idle")
            return
            
        # If it's a normal response (no pending actions)
        options = data.get("options", [])
        self.chat_popup.set_response(content, options=options)
        self.robot.set_state("success")

        # HYBRID MODE: If voice is enabled, speak the answer/question out loud
        try:
            import re
            from orchestra.config import settings
            if settings.voice_enabled and not content.startswith("PENDING_"):
                spoken = re.sub(r'```[\s\S]*?```', '', content)
                spoken = re.sub(r'https?://\S+', '', spoken)
                spoken = re.sub(r'[\*\_`#]', '', spoken).strip()
                if spoken and len(spoken) <= 300:
                    self.speak_requested.emit(spoken)
        except Exception:
            pass

        QTimer.singleShot(2500, lambda: self.robot.set_state("idle"))

    def set_voice_listening_ui(self, is_listening: bool):
        """Update mic button style when voice listening is active vs idle."""
        if hasattr(self, "chat_popup") and hasattr(self.chat_popup, "mic_btn"):
            if is_listening:
                self.chat_popup.mic_btn.setStyleSheet("""
                    QPushButton {
                        background: rgba(239, 68, 68, 0.4);
                        border: 1px solid #ef4444;
                        border-radius: 8px;
                        font-size: 14px;
                    }
                """)
                self.chat_popup.mic_btn.setToolTip("Listening for your voice... speak now!")
            else:
                self.chat_popup.mic_btn.setStyleSheet("""
                    QPushButton {
                        background: rgba(255, 255, 255, 0.05);
                        border: 1px solid rgba(255, 255, 255, 0.08);
                        border-radius: 8px;
                        font-size: 14px;
                    }
                    QPushButton:hover {
                        background: rgba(255, 255, 255, 0.1);
                    }
                """)
                self.chat_popup.mic_btn.setToolTip("Click to speak with DARKI (or use Alt+Space)")

    def _show_app_fallback_wizard(self, app_name: str, orig_action: str, orig_data_encoded: str):
        # 1. Fetch app status from backend
        try:
            resp = requests.get(f"{API_BASE}/api/system/check_app", params={"app_name": app_name}, timeout=10)
            status_data = resp.json()
        except Exception:
            status_data = {
                "installed": False,
                "app_name": app_name,
                "winget_id": None,
                "web_fallback": None,
                "store_query": app_name
            }

        # 2. Launch Wizard Dialog
        wizard = AppFallbackWizard(
            app_name=status_data.get("app_name", app_name),
            winget_id=status_data.get("winget_id"),
            web_fallback=status_data.get("web_fallback"),
            store_query=status_data.get("store_query"),
            parent=self
        )
        wizard.exec()

        choice = wizard.choice
        
        # Decode original context payload
        import base64
        import json
        orig_data = {}
        if orig_data_encoded:
            try:
                orig_data = json.loads(base64.b64decode(orig_data_encoded.encode('utf-8')).decode('utf-8'))
            except Exception as e:
                logger.error(f"Failed to decode orig_data: {e}")

        # 3. Process the choice
        if choice == AppFallbackWizard.CHOICE_INSTALL:
            self.chat_popup.set_response(f"✓ '{app_name}' installed successfully. Retrying action...")
            self._execute_fallback_action(orig_action, orig_data)
            
        elif choice == AppFallbackWizard.CHOICE_ALTERNATIVE:
            web_url = status_data.get("web_fallback")
            if web_url:
                import webbrowser
                webbrowser.open(web_url)
                self.chat_popup.set_response(f"✓ Opened web alternative at: {web_url}")
            else:
                if orig_action == "schedule_meeting":
                    resp = requests.post(
                        f"{API_BASE}/api/calendar/schedule",
                        json={
                            "subject": orig_data.get("subject", "Meeting"),
                            "date": orig_data.get("date", ""),
                            "time": orig_data.get("time", ""),
                            "duration": int(orig_data.get("duration", 60)),
                            "body": orig_data.get("body", "")
                        },
                        timeout=30
                    )
                    data = resp.json()
                    self.chat_popup.set_response(data.get("details", "Calendar file created and opened."))
                elif orig_action == "set_reminder":
                    resp = requests.post(
                        f"{API_BASE}/api/calendar/schedule",
                        json={
                            "subject": f"Reminder: {orig_data.get('message', 'Alert')}",
                            "date": orig_data.get("date", ""),
                            "time": orig_data.get("time", ""),
                            "duration": 15,
                            "body": "Reminder calendar entry created as email calendar fallback."
                        },
                        timeout=30
                    )
                    data = resp.json()
                    self.chat_popup.set_response(data.get("details", "Scheduled reminder on email calendar."))
                elif orig_action in ("draft_email", "send_email"):
                    import webbrowser
                    import urllib.parse
                    mailto_to = orig_data.get("to", "")
                    mailto_subj = urllib.parse.quote(orig_data.get("subject", ""))
                    mailto_body = urllib.parse.quote(orig_data.get("body", ""))
                    webbrowser.open(f"mailto:{mailto_to}?subject={mailto_subj}&body={mailto_body}")
                    self.chat_popup.set_response("✓ Opened default mail client via mailto: fallback.")
                else:
                    self.chat_popup.set_response("No alternative fallback available.")
                    
        elif choice == AppFallbackWizard.CHOICE_STORE:
            import webbrowser
            store_url = f"ms-windows-store://search/?query={status_data.get('store_query', app_name)}"
            webbrowser.open(store_url)
            self.chat_popup.set_response(f"✓ Opened Microsoft Store search for '{app_name}'.")
            
        elif choice == AppFallbackWizard.CHOICE_FALLBACK:
            if orig_action == "set_reminder":
                resp = requests.post(
                    f"{API_BASE}/api/calendar/reminder",
                    json={
                        "message": orig_data.get("message", ""),
                        "date": orig_data.get("date", ""),
                        "time": orig_data.get("time", "")
                    },
                    timeout=30
                )
                data = resp.json()
                self.chat_popup.set_response(data.get("details", "Scheduled native Windows popup reminder."))
            elif orig_action == "launch_app":
                resp = requests.post(
                    f"{API_BASE}/api/terminal/execute",
                    json={"command": orig_data.get("target", "")},
                    timeout=60
                )
                data = resp.json()
                self.chat_popup.set_response(data.get("formatted_output", "Raw command execution done."))
            else:
                self.chat_popup.set_response("No fallback execution handler configured.")
                
        elif choice == AppFallbackWizard.CHOICE_CANCEL:
            self.chat_popup.set_response("Canceled.")

    def _execute_fallback_action(self, orig_action: str, orig_data: dict):
        try:
            if orig_action == "launch_app":
                resp = requests.post(
                    f"{API_BASE}/api/terminal/execute",
                    json={"command": orig_data.get("target", "")},
                    timeout=60
                )
                data = resp.json()
                self.chat_popup.set_response(data.get("formatted_output", "Launched application."))
            elif orig_action == "schedule_meeting":
                resp = requests.post(
                    f"{API_BASE}/api/calendar/schedule",
                    json={
                        "subject": orig_data.get("subject", ""),
                        "date": orig_data.get("date", ""),
                        "time": orig_data.get("time", ""),
                        "duration": int(orig_data.get("duration", 60)),
                        "body": orig_data.get("body", "")
                    },
                    timeout=30
                )
                data = resp.json()
                self.chat_popup.set_response(data.get("details", "Meeting scheduled."))
            elif orig_action == "set_reminder":
                resp = requests.post(
                    f"{API_BASE}/api/calendar/reminder",
                    json={
                        "message": orig_data.get("message", ""),
                        "date": orig_data.get("date", ""),
                        "time": orig_data.get("time", "")
                    },
                    timeout=30
                )
                data = resp.json()
                self.chat_popup.set_response(data.get("details", "Reminder configured."))
            elif orig_action in ("draft_email", "send_email"):
                resp = requests.post(
                    f"{API_BASE}/api/email/send",
                    json={
                        "to": orig_data.get("to", ""),
                        "subject": orig_data.get("subject", ""),
                        "body": orig_data.get("body", "")
                    },
                    timeout=30
                )
                data = resp.json()
                self.chat_popup.set_response(data.get("details", "Email sent."))
        except Exception as e:
            self.chat_popup.set_response(f"Failed to execute retry action: {str(e)}")

        self.robot.set_state("success")
        QTimer.singleShot(2500, lambda: self.robot.set_state("idle"))

    def _on_chat_error(self, error_msg: str):
        self.chat_popup.set_loading(False)
        formatted_err = error_msg if error_msg.startswith(("❌", "⚠️")) else f"⚠️ {error_msg}"
        self.chat_popup.set_response(formatted_err)
        self.robot.set_state("error")
        QTimer.singleShot(2500, lambda: self.robot.set_state("idle"))

    def _show_review(self, title: str, content: str, command: str, action_type: str):
        self.chat_popup.set_response(f"⚠️ Review required: {title}")
        self.robot.set_state("approval")
        dialog = ReviewDialog(title, content, action_type=action_type, parent=self)
        result = dialog.exec()
        self.robot.set_state("idle")

        if dialog.was_approved():
            try:
                edited_content = dialog.get_edited_content().strip()
                # Check if this is a natural language redirection/correction rather than field edits
                is_correction = False
                lines = [l.strip() for l in edited_content.split("\n") if l.strip()]
                if len(lines) > 0:
                    first_line = lines[0].lower()
                    known_headers = ("command:", "code:", "message:", "subject:", "to:", "date:", "time:", "duration:")
                    if not any(first_line.startswith(h) for h in known_headers):
                        is_correction = True
                
                if is_correction:
                    self.chat_popup.show()
                    self._handle_chat(edited_content)
                    return

                if action_type == "terminal":
                    edited_fields = parse_edited_fields(edited_content)
                    final_command = edited_fields.get("command") or edited_fields.get("body") or command
                    resp = requests.post(
                        f"{API_BASE}/api/terminal/execute",
                        json={"command": final_command},
                        timeout=60,
                    )
                    data = resp.json()
                    self.chat_popup.set_response(data.get("formatted_output", "Done."))
                elif action_type == "sandbox":
                    edited_fields = parse_edited_fields(edited_content)
                    final_code = edited_fields.get("code") or edited_fields.get("body") or command
                    resp = requests.post(
                        f"{API_BASE}/api/sandbox/execute",
                        json={"code": final_code},
                        timeout=60,
                    )
                    data = resp.json()
                    self.chat_popup.set_response(data.get("formatted_output", "Done."))
                elif action_type == "email":
                    to_s, subj_s, body_s = command.split("|", 2)
                    edited_fields = parse_edited_fields(edited_content)
                    to_s = edited_fields.get("to") or to_s
                    subj_s = edited_fields.get("subject") or subj_s
                    body_s = edited_fields.get("body") or body_s

                    smtp_details = dialog.get_smtp_details()
                    req_payload = {
                        "to": to_s,
                        "subject": subj_s,
                        "body": body_s
                    }

                    if smtp_details and smtp_details.get("smtp_password"):
                        req_payload["smtp_server"] = smtp_details["smtp_server"]
                        req_payload["smtp_port"] = smtp_details["smtp_port"]
                        req_payload["smtp_email"] = smtp_details["smtp_email"]
                        req_payload["smtp_password"] = smtp_details["smtp_password"]

                        if smtp_details.get("save_to_env"):
                            try:
                                from orchestra.config import PROJECT_ROOT, settings
                                env_path = PROJECT_ROOT / ".env"
                                lines = []
                                if env_path.exists():
                                    with open(env_path, "r", encoding="utf-8") as f:
                                        lines = f.readlines()

                                updated_keys = {
                                    "SMTP_SERVER": smtp_details["smtp_server"],
                                    "SMTP_PORT": str(smtp_details["smtp_port"]),
                                    "SMTP_EMAIL": smtp_details["smtp_email"],
                                    "SMTP_PASSWORD": smtp_details["smtp_password"],
                                }

                                new_lines = []
                                written_keys = set()
                                for line in lines:
                                    matched = False
                                    for key, val in updated_keys.items():
                                        if line.strip().startswith(f"{key}="):
                                            new_lines.append(f"{key}={val}\n")
                                            written_keys.add(key)
                                            matched = True
                                            break
                                    if not matched:
                                        new_lines.append(line)

                                for key, val in updated_keys.items():
                                    if key not in written_keys:
                                        if new_lines and not new_lines[-1].endswith("\n"):
                                            new_lines[-1] += "\n"
                                        new_lines.append(f"{key}={val}\n")

                                with open(env_path, "w", encoding="utf-8") as f:
                                    f.writelines(new_lines)

                                # Update memory settings
                                settings.smtp_server = smtp_details["smtp_server"]
                                settings.smtp_port = smtp_details["smtp_port"]
                                settings.smtp_email = smtp_details["smtp_email"]
                                settings.smtp_password = smtp_details["smtp_password"]
                            except Exception as env_err:
                                logger.error(f"Failed to update .env: {env_err}")

                    resp = requests.post(
                        f"{API_BASE}/api/email/send",
                        json=req_payload,
                        timeout=30,
                    )
                    data = resp.json()
                    self.chat_popup.set_response(data.get("details", "Done."))
                elif action_type == "file_delete":
                    resp = requests.post(
                        f"{API_BASE}/api/files/delete",
                        json={"path": command},
                        timeout=30,
                    )
                    data = resp.json()
                    self.chat_popup.set_response(data.get("details", "Done."))
                elif action_type == "meeting_schedule":
                    subject_s, date_s, time_s, duration_s, body_s = command.split("|", 4)
                    edited_fields = parse_edited_fields(edited_content)
                    subject_s = edited_fields.get("subject") or subject_s
                    date_s = edited_fields.get("date") or date_s
                    time_s = edited_fields.get("time") or time_s
                    duration_s = str(edited_fields.get("duration") or duration_s)
                    body_s = edited_fields.get("body") or body_s
                    resp = requests.post(
                        f"{API_BASE}/api/calendar/schedule",
                        json={
                            "subject": subject_s,
                            "date": date_s,
                            "time": time_s,
                            "duration": int(duration_s),
                            "body": body_s
                        },
                        timeout=30,
                    )
                    data = resp.json()
                    self.chat_popup.set_response(data.get("details", "Done."))
                elif action_type == "reminder_set":
                    message_s, date_s, time_s = command.split("|", 2)
                    edited_fields = parse_edited_fields(edited_content)
                    message_s = edited_fields.get("message") or message_s
                    date_s = edited_fields.get("date") or date_s
                    time_s = edited_fields.get("time") or time_s
                    resp = requests.post(
                        f"{API_BASE}/api/calendar/reminder",
                        json={
                            "message": message_s,
                            "date": date_s,
                            "time": time_s
                        },
                        timeout=30,
                    )
                    data = resp.json()
                    self.chat_popup.set_response(data.get("details", "Done."))
                elif action_type == "app_install":
                    resp = requests.post(
                        f"{API_BASE}/api/system/install_app",
                        json={"app_name": command},
                        timeout=190,
                    )
                    data = resp.json()
                    self.chat_popup.set_response(data.get("details", "Done."))
                self.robot.set_state("success")
            except Exception as e:
                self.chat_popup.set_response(f"❌ Execution failed: {e}")
                self.robot.set_state("error")
        else:
            self.chat_popup.set_response("❌ Action rejected by user.")

        QTimer.singleShot(2500, lambda: self.robot.set_state("idle"))

    # --- Public API for external triggers (voice, hotkey) ---
    def activate_popup(self, prefill_text: str = ""):
        """Show the popup and optionally prefill the input."""
        if not self.chat_popup.isVisible():
            self._position_popup()
            self.chat_popup.show()
        if prefill_text:
            self.chat_popup.input_field.setText(prefill_text)
        self.chat_popup.input_field.setFocus()

    def submit_command(self, text: str):
        """Programmatically submit a command (used by voice listener)."""
        if not self.chat_popup.isVisible():
            self._position_popup()
            self.chat_popup.show()
        self._handle_chat(text)

    def set_tray_icon(self, tray_icon):
        self.tray_icon = tray_icon

    def cleanup(self):
        """Clean up resources."""
        if self.chat_popup:
            self.chat_popup.close()
