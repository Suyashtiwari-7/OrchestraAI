"""
OrchestraAI — Stepped Cyber-HUD Theme, Geometry & Tactile Pixel Controls
=========================================================================
Unified CRT-black (#051214) & phosphor mint (#78ffe2) design system:
  - Bundled Doto & Martian Mono font loading via QFontDatabase
  - Exact 20-vertex stepped pixel container clip/paint helpers (zero border-radius)
  - 8x8px matrix dot-grid background & ambient radial spot
  - Dual-pass phosphor glow compositing & 4x4 Bayer ordered dithering
  - Win32 WDA_EXCLUDEFROMCAPTURE helper so screen grabs never capture HUD chrome
  - Tactile PixelButton, LedIndicator, SegmentedLedBar, PixelSwitch, KeycapBadge,
    InlineConfirmButton, and CrtBeamAnimator
"""

from __future__ import annotations

from contextlib import contextmanager
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from PyQt6.QtCore import (
    QPoint,
    QPointF,
    QRect,
    QSize,
    Qt,
    QTimer,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QGuiApplication,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPolygon,
    QPolygonF,
    QRadialGradient,
    QRegion,
)
from PyQt6.QtWidgets import (
    QAbstractButton,
    QFrame,
    QPushButton,
    QWidget,
)

# =============================================================================
# Core Color Tokens
# =============================================================================
DEFAULT_PALETTE: Dict[str, str] = {
    "bg": "#051214",
    "panel": "#071a1c",
    "glass": "#03181a",
    "ink": "#e8fffa",
    "ink_2": "#b4d8d1",
    "ink_3": "#8ab8b0",
    "accent": "#78ffe2",
    "accent_hi": "#a8ffed",
    "accent_lo": "#5ce6c9",
    "accent_mid": "#28c4b8",
    "accent_deep": "#0e5c60",
    "accent_ink": "#032722",
    "line": "#1d4a48",
    "line_hi": "#2f7c74",
    "line_hot": "#4fbfa9",
    "danger": "#ffb4a8",
    "danger_bg": "#3c1315",
    "lime": "#7dffb3",
    "amber": "#ffd278",
    "led_off": "#1e3f3d",
    "seg_todo": "#14302f",
    "seg_done": "#2fae9b",
    "key_fill": "#0c2a2c",
    "key_border": "#2f6d66",
}


def resolve_theme_palette(
    profile: Optional[Dict[str, Any]] = None,
    use_character_tint: Optional[bool] = None,
) -> Dict[str, str]:
    """Return exact Cyber-HUD palette, optionally tinting --accent to active persona."""
    pal = dict(DEFAULT_PALETTE)
    if use_character_tint is None:
        try:
            from ..config import settings
            use_character_tint = bool(getattr(settings, "character_tint_enabled", False))
        except Exception:
            use_character_tint = False

    if use_character_tint and profile:
        theme = profile.get("theme") or {}
        acc = str(theme.get("accent") or "").strip()
        if acc.startswith("#") and len(acc) in (4, 7):
            c = QColor(acc)
            pal["accent"] = c.name()
            pal["accent_hi"] = c.lighter(128).name()
            pal["accent_lo"] = c.darker(115).name()
            pal["accent_mid"] = c.darker(135).name()
            pal["accent_deep"] = c.darker(260).name()
    return pal


# =============================================================================
# Font Registration (Doto + Martian Mono)
# =============================================================================
_FONTS_LOADED = False
_DISPLAY_FAMILY = "Doto"
_MONO_FAMILY = "Martian Mono SemiCondensed"


def _resolve_fonts_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        p = Path(sys._MEIPASS) / "orchestra" / "static" / "fonts"
        if p.exists():
            return p
    return Path(__file__).resolve().parent.parent / "static" / "fonts"


def ensure_cyber_fonts_loaded() -> Tuple[str, str]:
    """Load bundled static .ttf fonts once into Qt6 QFontDatabase and return exact family names."""
    global _FONTS_LOADED, _DISPLAY_FAMILY, _MONO_FAMILY
    if _FONTS_LOADED:
        return _DISPLAY_FAMILY, _MONO_FAMILY
    if QGuiApplication.instance() is None:
        return _DISPLAY_FAMILY, _MONO_FAMILY

    fdir = _resolve_fonts_dir()
    loaded_families: list[str] = []
    if fdir.is_dir():
        for font_file in sorted(fdir.glob("*.ttf")):
            try:
                fid = QFontDatabase.addApplicationFont(str(font_file))
                if fid >= 0:
                    loaded_families.extend(QFontDatabase.applicationFontFamilies(fid))
            except Exception:
                continue

    for fam in loaded_families:
        low = fam.lower()
        if "doto" in low:
            _DISPLAY_FAMILY = fam
        elif "martian" in low:
            _MONO_FAMILY = fam

    _FONTS_LOADED = True
    return _DISPLAY_FAMILY, _MONO_FAMILY


def display_font(pt: int = 16, weight: int = 800) -> QFont:
    fam, _ = ensure_cyber_fonts_loaded()
    f = QFont(fam, pt)
    if weight >= 850:
        f.setWeight(QFont.Weight.Black)
    elif weight >= 750:
        f.setWeight(QFont.Weight.ExtraBold)
    else:
        f.setWeight(QFont.Weight.Bold)
    return f


def mono_font(pt: int = 10, bold: bool = False, medium: bool = False) -> QFont:
    _, mono = ensure_cyber_fonts_loaded()
    f = QFont(mono, pt)
    f.setStyleHint(QFont.StyleHint.Monospace)
    if bold:
        f.setWeight(QFont.Weight.Bold)
    elif medium:
        f.setWeight(QFont.Weight.Medium)
    else:
        f.setWeight(QFont.Weight.Normal)
    return f


def mono_css_stack() -> str:
    _, mono = ensure_cyber_fonts_loaded()
    return f"'{mono}', 'Martian Mono', 'Cascadia Mono', 'Consolas', monospace"


def display_css_stack() -> str:
    fam, _ = ensure_cyber_fonts_loaded()
    return f"'{fam}', 'Doto', 'Cascadia Mono', monospace"


# =============================================================================
# 20-Vertex Stepped Pixel-Frame Geometry & Dot Grid Painters
# =============================================================================
def stepped_polygon_points(x: int, y: int, w: int, h: int, step: int = 2) -> list[QPoint]:
    """
    Exact 20-vertex stepped corner polygon matching CSS `.px` container clip-path:
      (2s,0) -> (w-2s,0) -> (w-2s,s) -> (w-s,s) -> (w-s,2s) -> (w,2s) -> ...
    """
    s = max(1, min(int(step), max(1, min(w, h) // 6)))
    x2, y2 = x + w, y + h
    coords = (
        (x + 2 * s, y),
        (x2 - 2 * s, y),
        (x2 - 2 * s, y + s),
        (x2 - s, y + s),
        (x2 - s, y + 2 * s),
        (x2, y + 2 * s),
        (x2, y2 - 2 * s),
        (x2 - s, y2 - 2 * s),
        (x2 - s, y2 - s),
        (x2 - 2 * s, y2 - s),
        (x2 - 2 * s, y2),
        (x + 2 * s, y2),
        (x + 2 * s, y2 - s),
        (x + s, y2 - s),
        (x + s, y2 - 2 * s),
        (x, y2 - 2 * s),
        (x, y + 2 * s),
        (x + s, y + 2 * s),
        (x + s, y + s),
        (x + 2 * s, y + s),
    )
    return [QPoint(int(px), int(py)) for px, py in coords]


def stepped_polygon_path(x: float, y: float, w: float, h: float, step: int = 2) -> QPainterPath:
    """Return QPainterPath for the 20-vertex stepped pixel container."""
    pts = stepped_polygon_points(int(round(x)), int(round(y)), max(6, int(round(w))), max(6, int(round(h))), step=step)
    poly = QPolygonF([QPointF(p) for p in pts])
    path = QPainterPath()
    path.addPolygon(poly)
    path.closeSubpath()
    return path


def stepped_polygon_region(w: int, h: int, step: int = 2) -> QRegion:
    """Return QRegion mask matching the stepped outer silhouette (for frameless window clipping)."""
    pts = stepped_polygon_points(0, 0, max(6, w), max(6, h), step=step)
    return QRegion(QPolygon(pts))


def paint_dot_grid(
    painter: QPainter,
    rect: QRect,
    glow_center: Optional[QPointF] = None,
    glow_radius: float = 160.0,
    dot_color: QColor = QColor(80, 210, 190, 22),
    grid_step: int = 8,
) -> None:
    """Paint the 8x8px matrix dot-grid background texture and optional faint ambient spot."""
    if glow_center is not None:
        rg = QRadialGradient(glow_center, glow_radius)
        rg.setColorAt(0.0, QColor(40, 170, 150, 42))
        rg.setColorAt(0.6, QColor(40, 170, 150, 14))
        rg.setColorAt(1.0, QColor(40, 170, 150, 0))
        painter.save()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(rg)
        painter.drawRect(rect)
        painter.restore()

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(dot_color)
    left = rect.left() - (rect.left() % grid_step) + 3
    top = rect.top() - (rect.top() % grid_step) + 3
    for yy in range(top, rect.bottom(), grid_step):
        for xx in range(left, rect.right(), grid_step):
            painter.drawRect(xx, yy, 1, 1)
    painter.restore()


def paint_stepped_panel(
    painter: QPainter,
    rect: QRect,
    fill_color: QColor,
    border_color: QColor,
    step: int = 2,
    border_w: int = 2,
    bottom_border_w: Optional[int] = None,
    draw_grid: bool = False,
    glow_center: Optional[QPointF] = None,
    focus_ring: bool = False,
    bg_color: QColor = QColor("#051214"),
) -> None:
    """
    Paint an outer stepped border polygon and inner inset fill polygon, matching `.px`.
    Zero border-radius / smooth arcs anywhere.
    """
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    outer_path = stepped_polygon_path(rect.x(), rect.y(), rect.width(), rect.height(), step=step)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(border_color)
    painter.drawPath(outer_path)

    bw = max(1, int(border_w))
    bbw = max(bw, int(bottom_border_w)) if bottom_border_w is not None else bw
    inner_rect = QRect(
        rect.x() + bw,
        rect.y() + bw,
        max(4, rect.width() - 2 * bw),
        max(4, rect.height() - bw - bbw),
    )
    inner_path = stepped_polygon_path(inner_rect.x(), inner_rect.y(), inner_rect.width(), inner_rect.height(), step=step)
    painter.setBrush(fill_color)
    painter.drawPath(inner_path)

    if draw_grid:
        painter.setClipPath(inner_path)
        paint_dot_grid(painter, inner_rect, glow_center=glow_center)

    if focus_ring:
        painter.setClipping(False)
        ring_rect = inner_rect.adjusted(1, 1, -1, -1)
        if ring_rect.width() > 6 and ring_rect.height() > 6:
            ring_path = stepped_polygon_path(ring_rect.x(), ring_rect.y(), ring_rect.width(), ring_rect.height(), step=max(1, step))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(bg_color, 2))
            painter.drawPath(ring_path)
    painter.restore()


# =============================================================================
# 4x4 Bayer Ordered Dithering & Dual-Pass Glow Helpers
# =============================================================================
BAYER_4X4 = (
    (0, 8, 2, 10),
    (12, 4, 14, 6),
    (3, 11, 1, 9),
    (15, 7, 13, 5),
)


def bayer_dither_qimage(
    source: QImage,
    target_w: Optional[int] = None,
    bg_hex: str = "#051214",
    mid_hex: str = "#0e5c60",
    mid2_hex: str = "#28c4b8",
    fg_hex: str = "#78ffe2",
    pixel_size: int = 2,
) -> QImage:
    """
    Convert any QImage into crisp 4x4 Bayer ordered-dithered Cyber-HUD artwork.
    Pure integer grid cells so cards never shimmer or look blurry.
    """
    if source.isNull():
        return QImage()
    img = source.convertToFormat(QImage.Format.Format_RGBA8888)
    ps = max(1, int(pixel_size))
    if target_w and target_w > 0:
        grid_w = max(16, int(round(target_w / ps)))
        grid_h = max(12, int(round(grid_w * img.height() / max(1, img.width()))))
        small = img.scaled(grid_w, grid_h, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    else:
        grid_w = max(8, img.width() // ps)
        grid_h = max(8, img.height() // ps)
        small = img.scaled(grid_w, grid_h, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)

    try:
        import numpy as np
        ptr = small.bits()
        ptr.setsize(small.sizeInBytes())
        rgba = np.frombuffer(ptr, dtype=np.uint8).reshape((grid_h, grid_w, 4))
        lum = (0.299 * rgba[:, :, 0] + 0.587 * rgba[:, :, 1] + 0.114 * rgba[:, :, 2]) / 255.0
        alpha = rgba[:, :, 3].astype(np.float32) / 255.0
        lum = lum * alpha

        bayer = np.array(BAYER_4X4, dtype=np.float32) / 16.0
        tiled = np.tile(bayer, ((grid_h + 3) // 4, (grid_w + 3) // 4))[:grid_h, :grid_w]
        # 4-tone quantize with Bayer threshold offset
        scaled = lum * 3.0 + (tiled - 0.5) * 0.85
        idx = np.clip(np.round(scaled), 0, 3).astype(np.uint8)

        palette_rgb = np.array([
            [QColor(bg_hex).red(), QColor(bg_hex).green(), QColor(bg_hex).blue(), 255],
            [QColor(mid_hex).red(), QColor(mid_hex).green(), QColor(mid_hex).blue(), 255],
            [QColor(mid2_hex).red(), QColor(mid2_hex).green(), QColor(mid2_hex).blue(), 255],
            [QColor(fg_hex).red(), QColor(fg_hex).green(), QColor(fg_hex).blue(), 255],
        ], dtype=np.uint8)
        dithered = palette_rgb[idx]
        if ps > 1:
            dithered = np.repeat(np.repeat(dithered, ps, axis=0), ps, axis=1)
        out_h, out_w = dithered.shape[0], dithered.shape[1]
        out_img = QImage(dithered.data, out_w, out_h, out_w * 4, QImage.Format.Format_RGBA8888).copy()
        return out_img
    except Exception:
        return img


def paint_dual_pass_path(
    painter: QPainter,
    path: QPainterPath,
    core_color: QColor,
    rim_color: QColor = QColor("#0e5c60"),
    core_w: float = 3.0,
    rim_w: float = 7.0,
) -> None:
    """Two-pass phosphor stroke: soft dark/glow halo underneath + bright neon core."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    halo = QColor(core_color)
    halo.setAlpha(60)
    painter.setPen(QPen(halo, rim_w + 4.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    painter.drawPath(path)

    rim = QColor(rim_color)
    rim.setAlpha(235)
    painter.setPen(QPen(rim, rim_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    painter.drawPath(path)

    painter.setPen(QPen(core_color, core_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    painter.drawPath(path)
    painter.restore()


# =============================================================================
# Win32 Screenshot Exclusion (WDA_EXCLUDEFROMCAPTURE)
# =============================================================================
WDA_NONE = 0x00000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011


def set_window_capture_excluded(widget: QWidget, excluded: bool = True) -> bool:
    """Toggle Win32 `WDA_EXCLUDEFROMCAPTURE` on a top-level Qt widget."""
    if widget is None or sys.platform != "win32" or os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return False
    try:
        if QGuiApplication.platformName() == "offscreen":
            return False
    except Exception:
        pass
    try:
        import ctypes
        hwnd = int(widget.winId())
        if not hwnd:
            return False
        flag = WDA_EXCLUDEFROMCAPTURE if excluded else WDA_NONE
        res = bool(ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, flag))
        setattr(widget, "_wda_excluded", excluded and res)
        return res
    except Exception:
        return False


def exclude_window_from_capture(widget: QWidget) -> bool:
    """Exclude a window from desktop captures (`ImageGrab`)."""
    return set_window_capture_excluded(widget, True)


@contextmanager
def temporary_capture_exclusion():
    """
    Temporarily exclude visible OrchestraAI Qt windows during internal `ImageGrab`
    calls (Circle-to-Ask / GuideRunner), then immediately restore `WDA_NONE` so user
    screenshots (`Win+Shift+S`, PrintScreen, etc.) can capture DARKI & chat popups.
    """
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance()
    toggled: list[QWidget] = []
    if app is not None and sys.platform == "win32" and os.environ.get("QT_QPA_PLATFORM") != "offscreen":
        try:
            if QGuiApplication.platformName() != "offscreen":
                for w in app.topLevelWidgets():
                    try:
                        if w.isVisible() and not getattr(w, "_wda_excluded", False):
                            if set_window_capture_excluded(w, True):
                                toggled.append(w)
                    except Exception:
                        continue
                if toggled:
                    app.processEvents()
                    try:
                        import ctypes
                        ctypes.windll.dwmapi.DwmFlush()
                    except Exception:
                        pass
                    time.sleep(0.02)
        except Exception:
            pass
    try:
        yield
    finally:
        for w in toggled:
            try:
                set_window_capture_excluded(w, False)
            except Exception:
                pass


# =============================================================================
# Tactile Cyber-HUD Controls
# =============================================================================
class PixelFrame(QFrame):
    """Stepped `.px` container widget with CRT-black fill & optional 8x8 dot grid."""

    def __init__(
        self,
        parent=None,
        step: int = 2,
        border_w: int = 2,
        fill_hex: str = DEFAULT_PALETTE["panel"],
        border_hex: str = DEFAULT_PALETTE["line"],
        draw_grid: bool = False,
        glow_center_frac: Optional[Tuple[float, float]] = None,
    ):
        super().__init__(parent)
        self._step = step
        self._bw = border_w
        self._fill = QColor(fill_hex)
        self._border = QColor(border_hex)
        self._draw_grid = draw_grid
        self._glow_frac = glow_center_frac
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def set_colors(self, fill_hex: Optional[str] = None, border_hex: Optional[str] = None) -> None:
        if fill_hex:
            self._fill = QColor(fill_hex)
        if border_hex:
            self._border = QColor(border_hex)
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        glow_pt = None
        if self._glow_frac is not None:
            glow_pt = QPointF(self.width() * self._glow_frac[0], self.height() * self._glow_frac[1])
        paint_stepped_panel(
            p,
            self.rect(),
            fill_color=self._fill,
            border_color=self._border,
            step=self._step,
            border_w=self._bw,
            draw_grid=self._draw_grid,
            glow_center=glow_pt,
        )


class PixelButton(QPushButton):
    """
    Stepped `.px` tactile button:
      variant="primary" -> #78ffe2 solid fill + #032722 dark ink (MAX ONE per view!)
      variant="ghost"   -> #071a1c fill + #2f7c74 border
      variant="danger"  -> #3c1315 fill + #ffb4a8 border
      variant="text"    -> transparent until hover
    """

    def __init__(
        self,
        text: str = "",
        variant: str = "ghost",
        accent_hex: str = DEFAULT_PALETTE["accent"],
        step: int = 2,
        parent=None,
    ):
        super().__init__(text, parent)
        self._variant = variant
        self._accent = accent_hex or DEFAULT_PALETTE["accent"]
        self._step = step
        self._hovered = False
        self._pressed_down = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFont(mono_font(9, bold=(variant == "primary")))
        self.setMinimumHeight(28)

    def set_variant(self, variant: str, accent_hex: Optional[str] = None) -> None:
        self._variant = variant
        if accent_hex:
            self._accent = accent_hex
        self.setFont(mono_font(9, bold=(variant == "primary")))
        self.update()

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self._pressed_down = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed_down = True
            self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        self._pressed_down = False
        self.update()
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event):
        p = QPainter(self)
        rect = self.rect()
        focused = self.hasFocus()
        acc = QColor(self._accent)
        line_hi = QColor(DEFAULT_PALETTE["line_hi"])
        line_hot = QColor(DEFAULT_PALETTE["line_hot"])
        panel = QColor(DEFAULT_PALETTE["panel"])
        ink = QColor(DEFAULT_PALETTE["ink"])

        if not self.isEnabled():
            fill = QColor("#071517")
            border = QColor("#14302f")
            txt = QColor("#4d7570")
        elif self._variant == "primary":
            fill = acc.lighter(110) if self._hovered else acc
            border = QColor(DEFAULT_PALETTE["accent_hi"]) if self._hovered else acc
            txt = QColor(DEFAULT_PALETTE["accent_ink"])
        elif self._variant == "danger":
            fill = QColor("#541a1d") if self._hovered else QColor(DEFAULT_PALETTE["danger_bg"])
            border = QColor(DEFAULT_PALETTE["danger"])
            txt = QColor(DEFAULT_PALETTE["danger"])
        elif self._variant == "text":
            fill = QColor("#0d2c2e") if self._hovered else QColor(0, 0, 0, 0)
            border = line_hi if self._hovered else QColor(0, 0, 0, 0)
            txt = acc if self._hovered else QColor(DEFAULT_PALETTE["ink_2"])
        else:  # ghost
            fill = QColor("#0c2a2c") if self._hovered else panel
            border = line_hot if self._hovered else line_hi
            txt = ink if self._hovered else QColor(DEFAULT_PALETTE["ink_2"])

        if focused:
            border = ink

        dy = 1 if self._pressed_down and self.isEnabled() else 0
        draw_rect = rect.adjusted(0, dy, 0, 0)
        if border.alpha() > 0 or fill.alpha() > 0:
            paint_stepped_panel(
                p,
                draw_rect,
                fill_color=fill,
                border_color=border,
                step=self._step,
                border_w=3 if focused else 2,
                focus_ring=focused,
            )

        p.setPen(txt)
        p.setFont(self.font())
        label = self.text().upper() if self._variant == "primary" else self.text()
        p.drawText(draw_rect, Qt.AlignmentFlag.AlignCenter, label)


class LedIndicator(QWidget):
    """8x8px crisp square LED status indicator ('off', 'on', 'busy', 'danger')."""

    def __init__(self, state: str = "off", accent_hex: str = DEFAULT_PALETTE["accent"], size: int = 8, parent=None):
        super().__init__(parent)
        self._size = max(6, int(size))
        self.setFixedSize(self._size + 8, self._size + 8)
        self._state = state
        self._accent = accent_hex
        self._blink_on = True
        self._timer = QTimer(self)
        self._timer.setInterval(450)  # 900ms steps(2)
        self._timer.timeout.connect(self._toggle_blink)
        self.set_state(state)

    def set_state(self, state: str, accent_hex: Optional[str] = None) -> None:
        self._state = state
        if accent_hex:
            self._accent = accent_hex
        if state == "busy":
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()
            self._blink_on = True
        self.update()

    def _toggle_blink(self):
        self._blink_on = not self._blink_on
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        cx = (self.width() - self._size) // 2
        cy = (self.height() - self._size) // 2

        if self._state == "off" or (self._state == "busy" and not self._blink_on):
            p.fillRect(cx, cy, self._size, self._size, QColor(DEFAULT_PALETTE["led_off"]))
            return

        col = QColor(DEFAULT_PALETTE["danger"] if self._state == "danger" else self._accent)
        halo = QColor(col)
        halo.setAlpha(95)
        p.fillRect(cx - 2, cy - 2, self._size + 4, self._size + 4, halo)
        p.fillRect(cx, cy, self._size, self._size, col)


class SegmentedLedBar(QWidget):
    """22x6px (step header) or 8x6px (progress) segmented LED bar."""

    def __init__(
        self,
        total: int = 4,
        current: int = 0,
        seg_w: int = 22,
        seg_h: int = 6,
        accent_hex: str = DEFAULT_PALETTE["accent"],
        parent=None,
    ):
        super().__init__(parent)
        self._total = max(1, int(total))
        self._current = max(0, int(current))
        self._seg_w = seg_w
        self._seg_h = seg_h
        self._gap = 5
        self._accent = accent_hex
        self.setFixedHeight(seg_h + 6)
        self.setMinimumWidth(self._total * (seg_w + self._gap))

    def set_progress(self, current: int, total: Optional[int] = None) -> None:
        if total is not None:
            self._total = max(1, int(total))
        self._current = max(0, min(self._total, int(current)))
        self.setMinimumWidth(self._total * (self._seg_w + self._gap))
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        y = (self.height() - self._seg_h) // 2
        x = 0
        for idx in range(self._total):
            if idx < self._current:
                col = QColor(DEFAULT_PALETTE["seg_done"])
            elif idx == self._current:
                col = QColor(self._accent)
                glow = QColor(col)
                glow.setAlpha(85)
                p.fillRect(x - 1, y - 1, self._seg_w + 2, self._seg_h + 2, glow)
            else:
                col = QColor(DEFAULT_PALETTE["seg_todo"])
            p.fillRect(x, y, self._seg_w, self._seg_h, col)
            x += self._seg_w + self._gap


class PixelSwitch(QAbstractButton):
    """44x24px stepped switch with 12x12px square knob stepping cleanly in 4 frames (180ms)."""

    def __init__(self, checked: bool = False, accent_hex: str = DEFAULT_PALETTE["accent"], parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self._accent = accent_hex
        self._knob_pos = 1.0 if checked else 0.0
        self._target_pos = self._knob_pos
        self._step_idx = 0
        self.setFixedSize(44, 24)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(45)  # 4 * 45ms = 180ms steps(4)
        self._anim_timer.timeout.connect(self._tick_step)
        self.toggled.connect(self._on_toggled)

    def _on_toggled(self, checked: bool):
        self._target_pos = 1.0 if checked else 0.0
        self._step_idx = 0
        self._anim_timer.start()

    def _tick_step(self):
        self._step_idx += 1
        frac = min(1.0, self._step_idx / 4.0)
        start = 0.0 if self._target_pos > 0.5 else 1.0
        self._knob_pos = start + (self._target_pos - start) * frac
        self.update()
        if frac >= 1.0:
            self._anim_timer.stop()

    def sizeHint(self) -> QSize:
        return QSize(44, 24)

    def paintEvent(self, _event):
        p = QPainter(self)
        on = self.isChecked()
        fill = QColor(DEFAULT_PALETTE["accent_deep"]) if on else QColor("#081d1f")
        border = QColor(self._accent) if on else QColor(DEFAULT_PALETTE["line_hi"])
        if self.hasFocus():
            border = QColor(DEFAULT_PALETTE["ink"])
        paint_stepped_panel(p, self.rect(), fill_color=fill, border_color=border, step=2, border_w=2, focus_ring=self.hasFocus())

        knob_x = int(round(6 + self._knob_pos * 20))
        knob_y = 6
        knob_col = QColor(self._accent) if on else QColor(DEFAULT_PALETTE["ink_3"])
        p.fillRect(knob_x, knob_y, 12, 12, knob_col)


class KeycapBadge(QWidget):
    """Physical keycap indicator (min 28x28, 4px bottom bevel that sinks 2px with glow on .set_down)."""

    def __init__(self, label: str, accent_hex: str = DEFAULT_PALETTE["accent"], parent=None):
        super().__init__(parent)
        self._label = label
        self._accent = accent_hex
        self._down = False
        self._font = mono_font(9, bold=True)
        w = max(28, len(label) * 9 + 16)
        self.setFixedSize(w, 28)

    def set_down(self, down: bool) -> None:
        if self._down != bool(down):
            self._down = bool(down)
            self.update()

    def set_label(self, label: str) -> None:
        self._label = label
        self.setFixedSize(max(28, len(label) * 9 + 16), 28)
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        acc = QColor(self._accent)
        if self._down:
            glow = QColor(acc)
            glow.setAlpha(60)
            p.fillRect(self.rect(), glow)
            r = QRect(0, 2, self.width(), self.height() - 2)
            paint_stepped_panel(
                p,
                r,
                fill_color=QColor("#113d40"),
                border_color=acc,
                step=2,
                border_w=2,
                bottom_border_w=2,
            )
            p.setPen(acc)
        else:
            paint_stepped_panel(
                p,
                self.rect(),
                fill_color=QColor(DEFAULT_PALETTE["key_fill"]),
                border_color=QColor(DEFAULT_PALETTE["key_border"]),
                step=2,
                border_w=2,
                bottom_border_w=4,
            )
            p.setPen(QColor(DEFAULT_PALETTE["ink"]))
            r = QRect(0, 0, self.width(), self.height() - 2)
        p.setFont(self._font)
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, self._label)


class InlineConfirmButton(QPushButton):
    """
    Zero-shift in-place confirm swap (`Quit` / `Delete` / `Clear` -> blinking red `Confirm`).
    Fixed width ensures surrounding controls never wrap or jump.
    """

    confirmed = pyqtSignal()

    def __init__(
        self,
        idle_text: str = "Quit",
        confirm_text: str = "Confirm",
        min_w: int = 84,
        parent=None,
    ):
        super().__init__(idle_text, parent)
        self._idle_text = idle_text
        self._confirm_text = confirm_text
        self._armed = False
        self._blink_on = True
        self.setFixedSize(max(min_w, 84), 28)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFont(mono_font(9, bold=True))

        self._blink_timer = QTimer(self)
        self._blink_timer.setInterval(300)  # 600ms steps(2)
        self._blink_timer.timeout.connect(self._tick_blink)

        self._disarm_timer = QTimer(self)
        self._disarm_timer.setSingleShot(True)
        self._disarm_timer.setInterval(3200)
        self._disarm_timer.timeout.connect(self.disarm)

        self.clicked.connect(self._on_clicked)

    def _on_clicked(self):
        if not self._armed:
            self._armed = True
            self._blink_on = True
            self.setText(self._confirm_text)
            self._blink_timer.start()
            self._disarm_timer.start()
            self.update()
        else:
            self.disarm()
            self.confirmed.emit()

    def disarm(self):
        self._armed = False
        self._blink_timer.stop()
        self._disarm_timer.stop()
        self.setText(self._idle_text)
        self.update()

    def _tick_blink(self):
        self._blink_on = not self._blink_on
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        if self._armed:
            fill = QColor("#8f2424") if self._blink_on else QColor(DEFAULT_PALETTE["danger_bg"])
            border = QColor(DEFAULT_PALETTE["danger"])
            txt = QColor("#ffffff") if self._blink_on else QColor(DEFAULT_PALETTE["danger"])
        else:
            fill = QColor(DEFAULT_PALETTE["panel"])
            border = QColor(DEFAULT_PALETTE["line_hi"])
            txt = QColor(DEFAULT_PALETTE["danger"])
        paint_stepped_panel(p, self.rect(), fill_color=fill, border_color=border, step=2, border_w=2)
        p.setPen(txt)
        p.setFont(self.font())
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.text())


# =============================================================================
# CRT Beam Open/Close Animation Helper
# =============================================================================
def crt_beam_open(widget: QWidget, target_height: Optional[int] = None, duration_ms: int = 240) -> None:
    """
    Animate a PyQt6 panel opening via CRT vertical scanline unfold (`steps(8)`).
    Safe no-op in offscreen test mode so headless unit tests never block on timers.
    """
    if widget is None:
        return
    try:
        if QGuiApplication.platformName() == "offscreen":
            widget.show()
            return
    except Exception:
        pass

    final_h = target_height or widget.sizeHint().height() or widget.height()
    if final_h < 24:
        widget.show()
        return

    anchor_y = widget.y()
    fixed_w = widget.width()
    widget._crt_final_h = final_h
    widget._crt_step = 0
    total_steps = 8

    old_max = widget.maximumHeight()
    old_min = widget.minimumHeight()
    widget._crt_bounds = (old_min, old_max)

    widget.setMinimumHeight(4)
    widget.setMaximumHeight(max(4, int(final_h * 0.04)))
    widget.resize(fixed_w, max(4, int(final_h * 0.04)))
    widget.show()

    timer = getattr(widget, "_crt_timer", None)
    if timer is not None:
        timer.stop()
    timer = QTimer(widget)
    timer.setInterval(max(16, duration_ms // total_steps))

    def _tick():
        widget._crt_step += 1
        frac = widget._crt_step / total_steps
        scale = 1.01 if widget._crt_step == total_steps - 1 else min(1.0, max(0.03, frac ** 0.7))
        cur_h = max(4, int(round(final_h * scale)))
        widget.setMaximumHeight(max(cur_h, old_max))
        widget.resize(fixed_w, cur_h)
        if widget._crt_step >= total_steps:
            timer.stop()
            widget.setMinimumHeight(old_min)
            widget.setMaximumHeight(old_max)
            widget.resize(fixed_w, final_h)
            if widget.y() != anchor_y:
                widget.move(widget.x(), anchor_y)

    timer.timeout.connect(_tick)
    widget._crt_timer = timer
    timer.start()
