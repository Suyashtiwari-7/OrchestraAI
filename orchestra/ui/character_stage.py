"""
OrchestraAI — Multi-Character Desktop Avatar Stage Widget
==========================================================
Renders the active desktop companion with state-reactive animation across:
  - "hud_rings": Procedural 60fps J.A.R.V.I.S. holographic Arc-Reactor core
  - "webp":      Animated chroma-keyed DARKI robot WebPs
  - "sprite":    Transparent PNG/WebP multi-state Anime Companion (Aiko) & custom packs
"""

import math
import random
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from PyQt6.QtCore import Qt, QTimer, QRect, QRectF, QPointF
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QConicalGradient,
    QImage,
    QMovie,
    QPainter,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PyQt6.QtWidgets import QLabel

from .pixel_theme import (
    DEFAULT_PALETTE,
    mono_font,
    paint_stepped_panel,
    resolve_theme_palette,
)


COLORS = {
    "accent_blue": QColor(59, 130, 246),
    "accent_green": QColor(16, 185, 129),
    "accent_red": QColor(239, 68, 68),
    "accent_yellow": QColor(245, 158, 11),
    "accent_cyan": QColor(56, 189, 248),
}


def _resolve_static_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "orchestra" / "static"
    return Path(__file__).resolve().parent.parent / "static"


class CharacterStageWidget(QLabel):
    """Multi-character avatar surface replacing the single-skin RobotWidget."""

    def __init__(self, size: int = 150, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setStyleSheet("background: transparent;")
        self.robot_size = size
        self.setFixedSize(size, size + 75)
        self._state = "idle"
        self._render_mode = "webp"
        self._character: Dict[str, Any] = {
            "id": "darki",
            "name": "DARKI",
            "render_mode": "webp",
            "assets": {
                "idle_gestures": ["basketball.webp", "football.webp", "golf.webp"],
                "greeting": "hii.webp",
                "listening": "hii.webp",
                "thinking": "working.webp",
                "success": "taskfinished.webp",
                "error": "hii.webp",
                "approval": "hii.webp",
            },
            "theme": {"accent": "#F97316", "accent_secondary": "#EA580C"},
        }

        self._accent_color = QColor(DEFAULT_PALETTE["accent"])
        self._accent_secondary = QColor(DEFAULT_PALETTE["accent_mid"])
        self._eye_color = COLORS["accent_cyan"]
        self._antenna_color = COLORS["accent_green"]
        self._idle_gestures = ["basketball.webp", "football.webp", "golf.webp"]
        self._idle_gesture = random.choice(self._idle_gestures)

        self._tick, self._hud_angle, self._hover_offset, self._eyes_open = 0, 0.0, 0.0, True
        self._show_holo_pad = False
        self._entrance_mode: Optional[str] = None
        self._entrance_progress = 1.0
        self._entrance_timer = QTimer(self)
        self._entrance_timer.setInterval(30)
        self._entrance_timer.timeout.connect(self._tick_entrance)
        self._blink_timer = QTimer(self)
        self._blink_timer.timeout.connect(self._toggle_blink)
        self._blink_timer.start(3200)

        self._hover_timer = QTimer(self)
        self._hover_timer.timeout.connect(self._update_hover)
        self._hover_timer.start(25)

        self._movies: Dict[str, QMovie] = {}
        self._frame_cache: Dict[tuple, QPixmap] = {}
        self._static_cache: Dict[str, QPixmap] = {}
        self._holo_dots = self._build_holo_lattice()

    @staticmethod
    def _build_holo_lattice() -> list[tuple[float, float, float, float, bool]]:
        """Precompute normalized (nx, ny, dist, phase, is_edge_spark) points for J.A.R.V.I.S. pixel-holo sphere."""
        rng = random.Random(42)
        pts: list[tuple[float, float, float, float, bool]] = []
        # Core dense grid + outer dissolving pixel shell (matches retro-hologram orb aesthetic)
        step = 0.125
        y = -1.08
        while y <= 1.081:
            x = -1.08
            while x <= 1.081:
                d = math.hypot(x, y)
                if d <= 0.82 or (d <= 1.08 and rng.random() < max(0.20, 1.05 - d)):
                    pts.append((x, y, d, rng.uniform(0.0, 2 * math.pi), d > 0.85))
                x += step
            y += step
        return pts

    def set_character(self, profile: Dict[str, Any]):
        """Hot-swap the rendered companion character immediately without restart."""
        if not profile:
            return
        self._character = profile
        self._render_mode = profile.get("render_mode", "webp")
        pal = resolve_theme_palette(profile)
        self._accent_color = QColor(pal["accent"])
        self._accent_secondary = QColor(pal["accent_mid"])

        assets = profile.get("assets") or {}
        gestures = assets.get("idle_gestures") or ["basketball.webp", "football.webp", "golf.webp"]
        if gestures:
            self._idle_gestures = list(gestures)
            self._idle_gesture = random.choice(self._idle_gestures)

        self._frame_cache.clear()
        self._static_cache.clear()
        self.update()

    def _get_movie(self, file_path: Path) -> QMovie:
        path_str = str(file_path)
        if path_str not in self._movies:
            movie = QMovie(path_str)
            movie.setCacheMode(QMovie.CacheMode.CacheAll)
            movie.frameChanged.connect(self._on_movie_frame)
            movie.start()
            self._movies[path_str] = movie
        return self._movies[path_str]

    def _update_hover(self):
        self._tick = (self._tick + 2) % 360
        self._hover_offset = 3.5 * math.sin(math.radians(self._tick))
        speed_mult = 2.6 if self._state in ("thinking", "working", "listening", "speaking") else 0.9
        self._hud_angle = (self._hud_angle + speed_mult * 1.8) % 360.0
        self.update()

    def _on_movie_frame(self, _frame_no: int):
        self.update()

    def set_state(self, state: str):
        normalized = "thinking" if state == "working" else state
        self._state = normalized
        if normalized == "listening":
            self._eye_color = COLORS["accent_yellow"]
            self._antenna_color = COLORS["accent_yellow"]
        elif normalized == "success":
            self._eye_color = COLORS["accent_green"]
            self._antenna_color = COLORS["accent_green"]
        elif normalized == "error":
            self._eye_color = COLORS["accent_red"]
            self._antenna_color = COLORS["accent_red"]
        elif normalized == "approval":
            self._eye_color = COLORS["accent_yellow"]
            self._antenna_color = COLORS["accent_yellow"]
        else:
            self._eye_color = COLORS["accent_cyan"]
            self._antenna_color = COLORS["accent_green"]
            if normalized == "idle" and self._idle_gestures:
                self._idle_gesture = random.choice(self._idle_gestures)
        self.update()

    def _toggle_blink(self):
        self._eyes_open = not self._eyes_open
        self.update()
        if not self._eyes_open:
            QTimer.singleShot(140, self._open_eyes)

    def _open_eyes(self):
        self._eyes_open = True
        self.update()

    def _state_color(self) -> QColor:
        if self._state == "listening":
            return QColor("#F59E0B") if self._render_mode == "hud_rings" else self._accent_color.lighter(115)
        if self._state == "success":
            return QColor("#10B981")
        if self._state == "error":
            return QColor("#EF4444")
        if self._state == "approval":
            return QColor("#F59E0B")
        return self._accent_color

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        s = self.robot_size
        cx = s // 2
        y_offset = self._hover_offset
        if self._entrance_mode == "drop" and self._entrance_progress < 1.0:
            p = self._entrance_progress
            y_offset -= max(0.0, (1.0 - p) * 32.0) * abs(math.cos(p * math.pi * 2.0))
        elif self._entrance_mode == "crt" and self._entrance_progress < 1.0:
            clip_h = max(4, int(self.height() * self._entrance_progress))
            painter.setClipRect(0, (self.height() - clip_h) // 2, self.width(), clip_h)

        # Floating shadow and Iridescent Prism Grounding Aura below companion
        shadow_y = s + 60
        if self._show_holo_pad:
            self._draw_holo_pad(painter, cx, shadow_y + 4, s)

        # 1. Soft Ambient Radial Ground Contact Shadow (anchors companion firmly to desktop)
        aura_rw = s * 0.52
        aura_rh = s * 0.18
        contact_shadow = QRadialGradient(QPointF(cx, shadow_y + 2), aura_rw * 1.15)
        contact_shadow.setColorAt(0.0, QColor(0, 0, 0, 185))
        contact_shadow.setColorAt(0.45, QColor(0, 0, 0, 95))
        contact_shadow.setColorAt(0.80, QColor(0, 0, 0, 30))
        contact_shadow.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(contact_shadow))
        painter.drawEllipse(QPointF(cx, shadow_y + 2), aura_rw * 1.15, aura_rh * 1.25)

        # 2. Rotating Iridescent Chromatic Prism Light Pool (grounds companion to the HUD with optical glass caustics)
        stops_prism = [
            (0.00, QColor(255, 255, 255, 255)),  # White specular flare
            (0.06, QColor(255, 235, 170, 230)),  # Solar diamond
            (0.14, QColor(255, 120, 40, 210)),   # Tangerine amber
            (0.24, QColor(244, 63, 130, 210)),   # Rose magenta
            (0.38, QColor(168, 85, 247, 215)),   # Electric violet
            (0.52, QColor(59, 130, 246, 220)),   # Royal sapphire
            (0.66, QColor(0, 242, 254, 230)),    # Glacial ice cyan
            (0.80, QColor(16, 185, 129, 215)),   # Emerald dispersion
            (0.92, QColor(245, 158, 11, 225)),   # Golden amber
            (1.00, QColor(255, 255, 255, 255)),  # Return to specular flare
        ]

        painter.save()
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Screen)

        # Layer A: Ultra-soft wide ground dispersion haze
        haze_grad = QConicalGradient(QPointF(cx, shadow_y + 2), self._hud_angle)
        for pos, col in stops_prism:
            haze_grad.setColorAt(pos, QColor(col.red(), col.green(), col.blue(), int(col.alpha() * 0.28)))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(haze_grad, 8.5))
        painter.drawEllipse(QPointF(cx, shadow_y + 2), aura_rw, aura_rh)

        # Layer B: Medium chromatic optical dispersion body
        mid_grad = QConicalGradient(QPointF(cx, shadow_y + 2), self._hud_angle)
        for pos, col in stops_prism:
            mid_grad.setColorAt(pos, QColor(col.red(), col.green(), col.blue(), int(col.alpha() * 0.65)))
        painter.setPen(QPen(mid_grad, 4.0))
        painter.drawEllipse(QPointF(cx, shadow_y + 2), aura_rw, aura_rh)

        # Layer C: Razor sharp caustic core line
        caustic_grad = QConicalGradient(QPointF(cx, shadow_y + 2), self._hud_angle)
        for pos, col in stops_prism:
            caustic_grad.setColorAt(pos, col)
        painter.setPen(QPen(caustic_grad, 1.6))
        painter.drawEllipse(QPointF(cx, shadow_y + 2), aura_rw, aura_rh)

        # Layer D: Directional specular caustic flare traveling along ground ellipse
        rad = math.radians(-self._hud_angle)
        fx = cx + aura_rw * math.cos(rad)
        fy = (shadow_y + 2) + aura_rh * math.sin(rad)
        g_flare_r = max(6.0, s * 0.08)
        ground_flare = QRadialGradient(QPointF(fx, fy), g_flare_r)
        ground_flare.setColorAt(0.0, QColor(255, 255, 255, 240))
        ground_flare.setColorAt(0.35, QColor(0, 242, 254, 120))
        ground_flare.setColorAt(0.70, QColor(168, 85, 247, 50))
        ground_flare.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.setBrush(QBrush(ground_flare))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(fx, fy), g_flare_r, g_flare_r * 0.6)

        painter.restore()

        # Invisible alpha=1 hit-surface so Win32 translucent window captures every click on the companion
        hit_r = s * 0.46
        hit_cy = self.height() - int(s * 0.50) + y_offset
        painter.setBrush(QBrush(QColor(0, 0, 0, 1)))
        painter.drawEllipse(QPointF(cx, hit_cy), hit_r, hit_r)

        if self._render_mode == "hud_rings":
            self._paint_jarvis_hud(painter, cx, s, y_offset)
        elif self._render_mode == "sprite":
            self._paint_sprite_character(painter, cx, s, y_offset)
        elif self._render_mode in ("organic_orb", "grok_orb", "wave_orb"):
            self._paint_organic_orb(painter, cx, s, y_offset)
        else:
            self._paint_webp_character(painter, cx, s, y_offset)

    # --------------------------------------------------------
    # Renderer 1: J.A.R.V.I.S. 60fps Dot-Matrix Hologram Sphere
    # --------------------------------------------------------
    def _paint_holo_dots(self, painter: QPainter, cx: int, cy: float, sphere_r: float, base_color: QColor, is_active: bool, pixel_sz: int, phase_t: float):
        rot_x = math.sin(math.radians(self._hud_angle * 0.5)) * 0.14
        br, bg, bb = base_color.red(), base_color.green(), base_color.blue()
        sr, sg, sb = self._accent_secondary.red(), self._accent_secondary.green(), self._accent_secondary.blue()

        for nx, ny, dist, dot_phase, is_edge in self._holo_dots:
            wave = math.sin(phase_t * 1.6 + dot_phase - dist * (4.5 if is_active else 2.2))
            z_depth = math.sqrt(max(0.0, 1.0 - min(0.98, dist * dist)))
            px, py = cx + (nx + rot_x * z_depth * 0.45) * sphere_r, cy + ny * sphere_r

            if dist < 0.22:
                col, sz = QColor(240, 252, 255, max(190, min(255, int(235 + 20 * wave)))), pixel_sz + 1
            elif dist < 0.44:
                mix = min(1.0, (dist - 0.16) / 0.30)
                col, sz = QColor(int(232 * (1 - mix) + br * mix), int(250 * (1 - mix) + bg * mix), int(255 * (1 - mix) + bb * mix), max(130, min(255, int(205 + 50 * wave)))), pixel_sz
            else:
                alpha = int((190 if not is_edge else 145) * max(0.26, 1.08 - dist * 0.65) * (0.72 + 0.28 * wave))
                use_sec = wave < -0.25
                col = QColor(sr if use_sec else br, sg if use_sec else bg, sb if use_sec else bb, max(50, min(245, alpha)))
                sz = pixel_sz if not is_edge else max(2, pixel_sz - 1)
            painter.fillRect(int(px - sz * 0.5), int(py - sz * 0.5), sz, sz, col)

    def _paint_jarvis_hud(self, painter: QPainter, cx: int, s: int, y_offset: float):
        cy = self.height() - int(s * 0.52) + y_offset
        base_color = self._state_color()
        is_active = self._state in ("listening", "speaking", "thinking")
        pulse = 0.90 + 0.10 * math.sin(math.radians(self._tick * (2.4 if is_active else 1.1)))
        sphere_r = s * 0.42 * (1.0 + 0.04 * (pulse - 0.90))

        glow = QRadialGradient(QPointF(cx, cy), sphere_r * 0.85)
        glow.setColorAt(0.0, QColor(224, 249, 255, 85 if is_active else 60))
        glow.setColorAt(0.42, QColor(base_color.red(), base_color.green(), base_color.blue(), 55 if is_active else 36))
        glow.setColorAt(1.0, QColor(base_color.red(), base_color.green(), base_color.blue(), 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(glow))
        painter.drawEllipse(QPointF(cx, cy), sphere_r * 0.85, sphere_r * 0.85)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        phase_t = math.radians(self._tick * (2.6 if is_active else 1.2))
        pixel_sz = max(3, int(round(s * 0.028)))
        self._paint_holo_dots(painter, cx, cy, sphere_r, base_color, is_active, pixel_sz, phase_t)

        br, bg, bb = base_color.red(), base_color.green(), base_color.blue()
        base_y = int(cy + sphere_r * 1.08)
        for i in range(-4, 5):
            bar_alpha = int(205 - abs(i) * 24 + 35 * math.sin(phase_t * 2.0 + i * 0.6))
            painter.fillRect(int(cx + i * (pixel_sz + 2) - pixel_sz * 0.5), base_y, pixel_sz, pixel_sz, QColor(br, bg, bb, max(75, min(245, bar_alpha))))

        if self._state in ("listening", "speaking"):
            for idx, dx in enumerate((-10, -5, 0, 5, 10)):
                amp = 3 + int(7 * abs(math.sin(phase_t * 2.0 + idx * 0.8)))
                painter.fillRect(int(cx + dx - 1), int(cy - amp), 3, amp * 2, QColor(255, 255, 255, 240))

        painter.restore()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self._state == "error":
            self._draw_state_badge(painter, cx, int(cy - sphere_r - 20))

    @staticmethod
    def _apply_chroma_key(scaled: QPixmap) -> QPixmap:
        img = scaled.toImage().convertToFormat(QImage.Format.Format_ARGB32)
        c = img.pixelColor(0, 0)
        is_green = (c.alpha() > 80 and c.green() > 45 and c.green() > c.red() * 1.05 and c.green() > c.blue() * 1.05)
        is_white = (c.alpha() > 80 and c.red() > 230 and c.green() > 230 and c.blue() > 230)
        if is_green or is_white:
            try:
                import numpy as np
                ptr = img.bits()
                ptr.setsize(img.sizeInBytes())
                arr = np.frombuffer(ptr, np.uint8).reshape((img.height(), img.width(), 4))
                b, g, r = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
                if is_green:
                    arr[(g > 48) & (g > r.astype(int) * 1.05) & (g > b.astype(int) * 1.05), 3] = 0
                elif is_white:
                    # Key out pure/near-white studio backdrop
                    arr[(r > 232) & (g > 232) & (b > 232), 3] = 0
                return QPixmap.fromImage(img)
            except Exception:
                pass
        return scaled

    def _cached_movie_pixmap(self, file_path: Path, max_dim: int, chroma_key: bool = False) -> Optional[QPixmap]:
        if not file_path.exists():
            return None
        movie = self._get_movie(file_path)
        cache_key = (str(file_path), movie.currentFrameNumber())
        if cache_key in self._frame_cache:
            return self._frame_cache[cache_key]
        pix = movie.currentPixmap()
        if pix.isNull():
            return None
        scaled = pix.scaled(max_dim, max_dim, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        if chroma_key:
            scaled = self._apply_chroma_key(scaled)
        self._frame_cache[cache_key] = scaled
        return scaled

    def _paint_sprite_character(self, painter: QPainter, cx: int, s: int, y_offset: float):
        base_dir = _resolve_static_dir()
        assets = self._character.get("assets") or {}
        lookup_state = "success" if self._state == "speaking" else self._state
        sprite_file = base_dir / (assets.get(lookup_state) or assets.get("idle") or "characters/anime/idle.png")
        if not sprite_file.exists():
            sprite_file = base_dir / assets.get("idle", "characters/anime/idle.png")

        if self._state in ("listening", "thinking", "speaking", "success", "approval"):
            state_col, halo_r, halo_cy = self._state_color(), s * 0.44, self.height() - int(s * 0.50) + y_offset
            halo = QRadialGradient(QPointF(cx, halo_cy), halo_r)
            halo.setColorAt(0.0, QColor(state_col.red(), state_col.green(), state_col.blue(), 75))
            halo.setColorAt(0.75, QColor(state_col.red(), state_col.green(), state_col.blue(), 25))
            halo.setColorAt(1.0, QColor(state_col.red(), state_col.green(), state_col.blue(), 0))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(halo))
            painter.drawEllipse(QPointF(cx, halo_cy), halo_r, halo_r)

        if sprite_file.suffix.lower() in (".webp", ".gif"):
            scaled = self._cached_movie_pixmap(sprite_file, s - 6)
        else:
            key_str = str(sprite_file)
            scaled = self._static_cache.get(key_str)
            if scaled is None and sprite_file.exists() and not (pix := QPixmap(key_str)).isNull():
                scaled = pix.scaled(s - 6, s - 6, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                self._static_cache[key_str] = scaled

        if not (scaled and not scaled.isNull()):
            self._paint_jarvis_hud(painter, cx, s, y_offset)
            return

        painter.drawPixmap(cx - scaled.width() // 2, self.height() - scaled.height() + int(y_offset), scaled)
        if self._state in ("listening", "thinking", "speaking", "error"):
            self._draw_state_badge(painter, cx, max(4, self.height() - scaled.height() - 18 + int(y_offset)))

    def _paint_webp_character(self, painter: QPainter, cx: int, s: int, y_offset: float):
        base_dir = _resolve_static_dir()
        assets = self._character.get("assets") or {}
        if self._state == "thinking":
            rel = assets.get("thinking", "working.webp")
        elif self._state == "idle":
            rel = self._idle_gesture if "." in str(self._idle_gesture) else f"{self._idle_gesture}.webp"
        else:
            fallback = "taskfinished.webp" if self._state == "success" else "hii.webp"
            rel = assets.get(self._state, fallback)

        if scaled := self._cached_movie_pixmap(base_dir / rel, s - 10, chroma_key=True):
            painter.drawPixmap(cx - scaled.width() // 2, self.height() - scaled.height() + int(y_offset), scaled)

    def _paint_organic_orb(self, painter: QPainter, cx: int, s: int, y_offset: float):
        cy = self.height() - int(s * 0.50) + y_offset
        base_r = s * 0.28
        is_active = self._state in ("listening", "speaking", "thinking")
        pulse = 1.0 + (0.12 if is_active else 0.04) * math.sin(math.radians(self._tick * 2.5))
        prog = (self._tick % 120) / 120.0
        base_phase = prog * (2.0 * math.pi)

        # 1. Topographic contour wave lines
        contour_specs = [
            (1.26, 1.8, 140, [(2, base_r * 0.11, 0.4, 1), (3, base_r * 0.08, 1.8, -1)]),
            (1.17, 2.0, 180, [(2, base_r * 0.13, 1.2, 1), (3, base_r * 0.09, 0.5, -2)]),
            (1.08, 2.0, 220, [(2, base_r * 0.10, 2.2, 1), (4, base_r * 0.05, 0.8, 2)]),
            (1.02, 1.8, 160, [(2, base_r * 0.09, 0.9, 1), (4, base_r * 0.05, 2.6, -1)]),
        ]

        def _make_loop(r_val, harm, steps=64):
            path = QPainterPath()
            pts = []
            for i in range(steps):
                th = (i / steps) * (2.0 * math.pi)
                r_c = r_val
                for freq, amp, p_off, spd in harm:
                    r_c += amp * math.sin(freq * th + p_off + spd * base_phase)
                    r_c += (amp * 0.3) * math.cos((freq + 1) * th - p_off - (spd * 2) * base_phase)
                pts.append(QPointF(cx + r_c * math.cos(th), cy + r_c * math.sin(th)))
            n = len(pts)
            path.moveTo(pts[0])
            for i in range(n):
                p0, p1, p2, p3 = pts[(i - 1) % n], pts[i], pts[(i + 1) % n], pts[(i + 2) % n]
                path.cubicTo(
                    p1.x() + (p2.x() - p0.x()) / 6.0, p1.y() + (p2.y() - p0.y()) / 6.0,
                    p2.x() - (p3.x() - p1.x()) / 6.0, p2.y() - (p3.y() - p1.y()) / 6.0,
                    p2.x(), p2.y()
                )
            path.closeSubpath()
            return path

        for r_mult, pw, a, harm in contour_specs:
            lp = _make_loop(base_r * r_mult * pulse, harm)
            pen = QPen(QColor(235, 242, 255, a))
            pen.setWidthF(pw)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(lp)

        # 2. Central obsidian blob
        blob_harm = [(2, base_r * 0.12, 1.5, 1), (3, base_r * 0.08, 2.8, -1)]
        bp = _make_loop(base_r * 0.95 * pulse, blob_harm)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(7, 8, 11, 255))
        painter.drawPath(bp)

        bp_pen = QPen(QColor(215, 225, 240, 190))
        bp_pen.setWidthF(1.8)
        painter.setPen(bp_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(bp)

        # 3. Pure white capsule eyes
        eye_squish = 1.0 if self._eyes_open else 0.08
        eye_h = base_r * 0.54 * eye_squish
        eye_w = max(3.0, base_r * 0.20)
        cr = min(eye_w / 2.0, eye_h / 2.0)
        spacing = base_r * 0.18

        left_x = cx - spacing / 2.0 - eye_w
        right_x = cx + spacing / 2.0
        eye_y = cy - eye_h / 2.0

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, 255))
        painter.drawRoundedRect(QRectF(left_x, eye_y, eye_w, eye_h), cr, cr)
        painter.drawRoundedRect(QRectF(right_x, eye_y, eye_w, eye_h), cr, cr)

        if self._state in ("listening", "thinking", "speaking", "error"):
            self._draw_state_badge(painter, cx, max(4, int(cy - base_r * 1.4 - 10)))

    def set_holo_pad_visible(self, visible: bool) -> None:
        self._show_holo_pad = bool(visible)
        self.update()

    def play_entrance(self, mode: str = "materialize") -> None:
        """Play wizard stage entrance ('materialize' | 'crt' | 'drop')."""
        self._entrance_mode = mode
        self._entrance_progress = 0.0
        self._entrance_timer.start()

    def _tick_entrance(self) -> None:
        self._entrance_progress = min(1.0, self._entrance_progress + 0.09)
        self.update()
        if self._entrance_progress >= 1.0:
            self._entrance_timer.stop()
            self._entrance_mode = None

    def _draw_holo_pad(self, painter: QPainter, cx: int, y: float, s: int) -> None:
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(QColor(DEFAULT_PALETTE["line_hi"]), 1.5, Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.setBrush(QBrush(QColor(14, 92, 96, 38)))
        painter.drawEllipse(QPointF(cx, y), s * 0.42, s * 0.11)
        painter.restore()

    def _draw_state_badge(self, painter: QPainter, cx: int, y: int):
        labels = {
            "listening": "LISTENING...",
            "thinking": "THINKING...",
            "speaking": "SPEAKING...",
            "error": "ALERT",
        }
        text = labels.get(self._state)
        if not text:
            return
        pill_w = 104
        pill_h = 22
        x = cx - pill_w // 2
        col = self._state_color()

        paint_stepped_panel(
            painter,
            QRect(int(x), int(y), pill_w, pill_h),
            fill_color=QColor(DEFAULT_PALETTE["bg"]),
            border_color=col,
            step=2,
            border_w=2,
        )

        painter.setPen(QColor(DEFAULT_PALETTE["ink"]))
        painter.setFont(mono_font(8, bold=True))
        painter.drawText(QRectF(x, y, pill_w, pill_h), Qt.AlignmentFlag.AlignCenter, text)


# Backward-compatible class alias
RobotWidget = CharacterStageWidget
