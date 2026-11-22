"""
OrchestraAI — Spatial 3D & Glassmorphic UI Theme Engine
=========================================================
Implements Apple visionOS, Arc Browser, and Raycast-inspired visual primitives for PyQt6:
- Frosted glass surfaces with 1px top-lit specular borders
- 18px-24px squircle rounded corner paths (anti-aliased)
- Minimalist OLED obsidian palette with electric cyan / azure accents
- Smooth spring-eased micro-animations and spatial depth layers
"""

from typing import Any, Dict, Optional
from PyQt6.QtCore import Qt, QRect, QRectF, QPointF, QTimer, pyqtSignal, QSize
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QConicalGradient,
    QFont,
    QFontMetrics,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PyQt6.QtWidgets import QFrame, QPushButton, QWidget

SPATIAL_PALETTE: Dict[str, str] = {
    "bg": "#07080A",
    "surface": "#0D0E13",
    "card": "#15171F",
    "panel": "rgba(14, 16, 23, 0.75)",
    "glass": "rgba(21, 23, 31, 0.65)",
    "ink": "#F4F4F6",
    "ink_2": "#8E929E",
    "ink_3": "#71717A",
    "ink_muted": "#8E929E",
    "ink_subtle": "#71717A",
    "accent": "#FF5B00",
    "accent_hi": "#FF7A33",
    "accent_mid": "#E05000",
    "accent_deep": "#662400",
    "accent_ink": "#1A0A02",
    "line": "rgba(255, 255, 255, 0.08)",
    "line_hi": "rgba(255, 255, 255, 0.22)",
    "line_hot": "rgba(255, 91, 0, 0.65)",
    "danger": "#FF453A",
    "danger_bg": "rgba(255, 69, 58, 0.18)",
    "border_specular": "rgba(255, 255, 255, 0.28)",
    "border_subtle": "rgba(255, 255, 255, 0.08)",
    "shadow_color": "rgba(0, 0, 0, 0.85)",
}


def _parse_spatial_color(c: Any, default_alpha: int = 55) -> QColor:
    """Parse color into QColor, strictly enforcing frosted glass translucency."""
    if isinstance(c, QColor):
        col = QColor(c)
        if col.alpha() > 65:
            col.setAlpha(55)
        return col
    if not c:
        return QColor(14, 20, 32, default_alpha)
    s = str(c).strip()
    if s.startswith("rgba(") and s.endswith(")"):
        try:
            parts = [p.strip() for p in s[5:-1].split(",")]
            if len(parts) == 4:
                alpha_val = min(65, int(float(parts[3]) * 255))
                return QColor(int(parts[0]), int(parts[1]), int(parts[2]), alpha_val)
        except Exception:
            pass
    col = QColor(s)
    if col.isValid():
        if col.alpha() > 65 or (s.startswith("#") or not s.startswith("rgba")):
            col.setAlpha(default_alpha)
        return col
    return QColor(14, 20, 32, default_alpha)


def resolve_spatial_palette(profile: Optional[Dict[str, Any]] = None, use_character_tint: bool = True) -> Dict[str, str]:
    """Resolve active palette with optional persona accent override."""
    pal = dict(SPATIAL_PALETTE)
    if profile and use_character_tint:
        theme = profile.get("theme") or {}
        accent = theme.get("accent")
        if accent and str(accent).startswith("#"):
            pal["accent"] = str(accent)
            try:
                c = QColor(str(accent))
                pal["accent_hi"] = c.lighter(130).name()
                pal["accent_deep"] = c.darker(180).name()
                pal["line_hot"] = f"rgba({c.red()}, {c.green()}, {c.blue()}, 0.50)"
            except Exception:
                pass
    return pal


def spatial_font(size: int | float = 12, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    """Return crisp, modern UI font matching Apple/Windows high-DPI standards."""
    font = QFont("Segoe UI")
    font.setPointSizeF(float(size))
    font.setFamilies(["Segoe UI", "SF Pro Text", "Inter", "Helvetica Neue", "Arial", "sans-serif"])
    font.setWeight(weight)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    return font


def spatial_font_css_stack() -> str:
    """Return CSS font stack for QSS stylesheets."""
    return "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Inter', 'Geist Sans', sans-serif"


def paint_spatial_glass_panel(
    painter: QPainter,
    rect: QRect | QRectF,
    radius: float = 18.0,
    fill_color: Optional[QColor] = None,
    border_color: Optional[QColor] = None,
    accent_color: Optional[QColor] = None,
    border_opacity: float = 0.28,
    border_w: float = 1.0,
) -> None:
    """
    Paint a visionOS-inspired frosted glass panel (Ref: Images 1, 2, 3):
    - Translucent smoked glass gradient base
    - Subtle dual chromatic edge refraction (cyan top-left, copper bottom-right)
    - Multi-pass top-lit crisp specular rim reflection
    - Anti-aliased squircle rounded corners
    """
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    rf = QRectF(rect) if isinstance(rect, QRect) else rect

    path = QPainterPath()
    path.addRoundedRect(rf, radius, radius)

    # 1. Base Glass Fill (Translucent Smoked Glass - never opaque!)
    if fill_color:
        fc = QColor(fill_color)
        if fc.alpha() > 65:
            fc.setAlpha(55)
        painter.fillPath(path, fc)
    else:
        bg_gradient = QLinearGradient(rf.topLeft(), rf.bottomLeft())
        bg_gradient.setColorAt(0.0, QColor(22, 30, 48, 40))
        bg_gradient.setColorAt(0.45, QColor(14, 20, 32, 55))
        bg_gradient.setColorAt(1.0, QColor(8, 12, 20, 68))
        painter.fillPath(path, bg_gradient)

    # 2. Subtle chromatic refraction tints (Images 2, 3)
    corner_glow = QRadialGradient(rf.topLeft(), min(rf.width(), rf.height()) * 0.9)
    corner_glow.setColorAt(0.0, QColor(0, 242, 254, 26))
    corner_glow.setColorAt(0.7, QColor(0, 242, 254, 0))
    painter.fillPath(path, corner_glow)

    warm_glow = QRadialGradient(rf.bottomRight(), min(rf.width(), rf.height()) * 0.8)
    warm_glow.setColorAt(0.0, QColor(245, 158, 60, 20))
    warm_glow.setColorAt(0.7, QColor(245, 158, 60, 0))
    painter.fillPath(path, warm_glow)

    # 3. Accent tint glow if provided
    if accent_color:
        radial_glow = QRadialGradient(rf.center(), min(rf.width(), rf.height()) * 0.85)
        c_glow = QColor(accent_color)
        c_glow.setAlpha(28)
        radial_glow.setColorAt(0.0, c_glow)
        radial_glow.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.fillPath(path, radial_glow)

    # 4. Multi-Pass Specular Top-Lit Border
    if border_color:
        bc = QColor(border_color)
        pen = QPen(bc, border_w)
    else:
        border_pen_gradient = QLinearGradient(rf.topLeft(), rf.bottomLeft())
        top_alpha = min(230, max(120, int(border_opacity * 255 * 1.8)))
        mid_alpha = max(25, int(border_opacity * 255 * 0.6))
        bot_alpha = max(15, int(border_opacity * 255 * 0.25))
        border_pen_gradient.setColorAt(0.0, QColor(255, 255, 255, top_alpha))
        border_pen_gradient.setColorAt(0.45, QColor(255, 255, 255, mid_alpha))
        border_pen_gradient.setColorAt(1.0, QColor(255, 255, 255, bot_alpha))
        pen = QPen(border_pen_gradient, border_w)

    pen.setCosmetic(True)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(path)

    painter.restore()


def paint_circular_glass_lens(
    painter: QPainter,
    rect: QRect | QRectF,
    accent_color: Optional[QColor] = None,
    pulse: float = 0.0,
    title_text: str = "DARKI",
    sub_text: str = "SPATIAL CORE",
) -> None:
    """
    Paint a photorealistic 3D circular glass lens disk widget (Ref: Image 4):
    - Convex smoked glass lens base (translucent refraction)
    - Dual chromatic refraction arcs: cyan on left, warm copper/bronze on right
    - Concentric inner specular ring
    - Crisp top-lit specular rim bevel
    - Crisp vector typography in center when size permits
    """
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    rf = QRectF(rect) if isinstance(rect, QRect) else rect
    center = rf.center()
    radius = min(rf.width(), rf.height()) / 2.0 - 2.0
    if radius <= 4:
        painter.restore()
        return

    lens_rect = QRectF(center.x() - radius, center.y() - radius, radius * 2.0, radius * 2.0)
    path = QPainterPath()
    path.addEllipse(lens_rect)

    # 1. Base Lens Convex Smoked Radial Fill (Translucent)
    base_grad = QRadialGradient(center.x() - radius * 0.3, center.y() - radius * 0.35, radius * 1.6)
    base_grad.setColorAt(0.0, QColor(255, 255, 255, 65))
    base_grad.setColorAt(0.35, QColor(20, 28, 44, 48))
    base_grad.setColorAt(0.80, QColor(10, 14, 24, 70))
    base_grad.setColorAt(1.0, QColor(5, 7, 12, 88))
    painter.fillPath(path, base_grad)

    # 2. Chromatic Refraction Left Arc (Cyan)
    cyan_center = QPointF(lens_rect.left() + radius * 0.25, center.y())
    cyan_glow = QRadialGradient(cyan_center, radius * 0.85)
    cyan_glow.setColorAt(0.0, QColor(0, 242, 254, 110 + int(pulse * 45)))
    cyan_glow.setColorAt(0.65, QColor(0, 114, 255, 35))
    cyan_glow.setColorAt(1.0, QColor(0, 0, 0, 0))
    painter.fillPath(path, cyan_glow)

    # 3. Chromatic Refraction Right Arc (Warm Copper / Bronze)
    copper_center = QPointF(lens_rect.right() - radius * 0.25, center.y())
    copper_glow = QRadialGradient(copper_center, radius * 0.85)
    copper_glow.setColorAt(0.0, QColor(245, 158, 60, 95 + int(pulse * 40)))
    copper_glow.setColorAt(0.65, QColor(217, 85, 25, 30))
    copper_glow.setColorAt(1.0, QColor(0, 0, 0, 0))
    painter.fillPath(path, copper_glow)

    # 4. Concentric Inner Specular Ring (Image 4)
    inner_r = radius * 0.80
    inner_rect = QRectF(center.x() - inner_r, center.y() - inner_r, inner_r * 2.0, inner_r * 2.0)
    inner_pen = QPen(QColor(255, 255, 255, 75), 1.0)
    inner_pen.setCosmetic(True)
    painter.setPen(inner_pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawEllipse(inner_rect)

    # 5. Outer Top-Lit Specular Bevel
    outer_pen_grad = QLinearGradient(lens_rect.topLeft(), lens_rect.bottomLeft())
    outer_pen_grad.setColorAt(0.0, QColor(255, 255, 255, 225))
    outer_pen_grad.setColorAt(0.5, QColor(255, 255, 255, 80))
    outer_pen_grad.setColorAt(1.0, QColor(255, 255, 255, 35))
    outer_pen = QPen(outer_pen_grad, 1.5)
    outer_pen.setCosmetic(True)
    painter.setPen(outer_pen)
    painter.drawEllipse(lens_rect)

    # 6. Center Typography (when large enough, e.g. radius >= 36)
    if radius >= 36:
        painter.setBrush(Qt.BrushStyle.NoBrush)
        # Title text (e.g. DARKI)
        painter.setPen(QColor(240, 244, 250))
        painter.setFont(spatial_font(12 if radius >= 45 else 10, QFont.Weight.Bold))
        title_r = QRectF(center.x() - inner_r, center.y() - 18, inner_r * 2, 18)
        painter.drawText(title_r, Qt.AlignmentFlag.AlignCenter, title_text)

        # Sub text (e.g. SPATIAL CORE)
        accent_col = accent_color or QColor(0, 242, 254)
        painter.setPen(accent_col)
        painter.setFont(spatial_font(8 if radius >= 45 else 7, QFont.Weight.DemiBold))
        sub_r = QRectF(center.x() - inner_r, center.y() + 2, inner_r * 2, 14)
        painter.drawText(sub_r, Qt.AlignmentFlag.AlignCenter, sub_text)

        # Micro tap hint
        if radius >= 48:
            painter.setPen(QColor(162, 176, 198, 180))
            painter.setFont(spatial_font(7, QFont.Weight.Normal))
            hint_r = QRectF(center.x() - inner_r, center.y() + 17, inner_r * 2, 12)
            painter.drawText(hint_r, Qt.AlignmentFlag.AlignCenter, "Tap to Speak")

    painter.restore()


class MacTrafficLight(QPushButton):
    """Native macOS gem traffic light window control (Ref: Image 1)."""

    def __init__(self, color_hex: str, symbol: str = "", tooltip: str = "", slot=None, parent=None):
        super().__init__(parent)
        self.setFixedSize(14, 14)
        self._color = QColor(color_hex)
        self._symbol = symbol
        self.setToolTip(tooltip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        if slot is not None:
            self.clicked.connect(slot)

    def text(self) -> str:
        return self._symbol or "⛶"

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)

        # Gem gradient fill
        grad = QLinearGradient(r.topLeft(), r.bottomLeft())
        grad.setColorAt(0.0, self._color.lighter(118))
        grad.setColorAt(1.0, self._color.darker(108))
        painter.setBrush(grad)
        painter.setPen(QPen(self._color.darker(140), 0.6))
        painter.drawEllipse(r)

        # Top specular shine
        shine_r = QRectF(3.0, 2.0, 6.0, 3.2)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, 140))
        painter.drawEllipse(shine_r)

        # Hover glyph
        if self.underMouse() and self._symbol:
            painter.setPen(QColor(0, 0, 0, 170))
            painter.setFont(spatial_font(7, QFont.Weight.Bold))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._symbol)


def paint_chamfered_glass_card(
    painter: QPainter,
    rect: QRect | QRectF,
    chamfer: float = 14.0,
    accent_color: Optional[QColor] = None,
    is_hover: bool = False,
) -> None:
    """
    Paint a squircle frosted glass card with 45-degree chamfered corners (Ref: Images 2 & 3):
    - Chamfered squircle path
    - Translucent smoked glass fill
    - Diagonal warm copper/gold refraction light streak
    - Top-lit 1px specular bevel rim
    """
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    rf = QRectF(rect) if isinstance(rect, QRect) else rect
    c = min(chamfer, min(rf.width(), rf.height()) * 0.24)

    path = QPainterPath()
    path.moveTo(rf.left() + c, rf.top())
    path.lineTo(rf.right() - c, rf.top())
    path.lineTo(rf.right(), rf.top() + c)
    path.lineTo(rf.right(), rf.bottom() - c)
    path.lineTo(rf.right() - c, rf.bottom())
    path.lineTo(rf.left() + c, rf.bottom())
    path.lineTo(rf.left(), rf.bottom() - c)
    path.lineTo(rf.left(), rf.top() + c)
    path.closeSubpath()

    # 1. Base smoked translucent fill
    bg_grad = QLinearGradient(rf.topLeft(), rf.bottomLeft())
    base_a = 65 if is_hover else 48
    bg_grad.setColorAt(0.0, QColor(24, 32, 48, base_a))
    bg_grad.setColorAt(1.0, QColor(10, 14, 24, base_a + 20))
    painter.fillPath(path, bg_grad)

    # 2. Diagonal warm copper/gold light streak (Ref: Image 2)
    streak = QLinearGradient(rf.bottomLeft(), rf.topRight())
    streak.setColorAt(0.0, QColor(0, 0, 0, 0))
    streak.setColorAt(0.42, QColor(245, 158, 60, 26 if is_hover else 16))
    streak.setColorAt(0.52, QColor(255, 255, 255, 36 if is_hover else 20))
    streak.setColorAt(0.68, QColor(0, 242, 254, 22 if is_hover else 12))
    streak.setColorAt(1.0, QColor(0, 0, 0, 0))
    painter.fillPath(path, streak)

    # 3. Specular chamfered perimeter border
    border_grad = QLinearGradient(rf.topLeft(), rf.bottomLeft())
    border_grad.setColorAt(0.0, QColor(255, 255, 255, 220 if is_hover else 160))
    border_grad.setColorAt(0.5, QColor(255, 255, 255, 80 if is_hover else 45))
    border_grad.setColorAt(1.0, QColor(255, 255, 255, 40 if is_hover else 20))
    pen = QPen(border_grad, 1.2 if is_hover else 1.0)
    pen.setCosmetic(True)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(path)

    # 4. Accent corner highlight if hover
    if is_hover and accent_color:
        acc_pen = QPen(QColor(accent_color.red(), accent_color.green(), accent_color.blue(), 140), 1.0)
        acc_pen.setCosmetic(True)
        painter.setPen(acc_pen)
        painter.drawPath(path)

    painter.restore()


class SpatialChamferedCard(QPushButton):
    """
    Day-to-day task card with 45-degree chamfered squircle glass geometry (Ref: Images 2 & 3).
    Renders icon orb, crisp title, subtitle, and smooth hover physics.
    """

    def __init__(
        self,
        title: str,
        subtitle: str,
        icon: str = "⚡",
        accent_hex: str = "#00F2FE",
        prompt: str = "",
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.title = title
        self.subtitle = subtitle
        self.icon = icon
        self._accent = QColor(accent_hex)
        self.prompt = prompt or f"{title}: {subtitle}"
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(46)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setToolTip(self.prompt)

    def text(self) -> str:
        return self.title

    def paintEvent(self, event):
        painter = QPainter(self)
        is_hover = self.underMouse()
        rect = self.rect()

        # 1. Draw Chamfered Glass Card Backing
        paint_chamfered_glass_card(painter, rect, chamfer=14.0, accent_color=self._accent, is_hover=is_hover)

        # 2. Draw Icon Orb
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        icon_rect = QRectF(10, (rect.height() - 28) / 2.0, 28, 28)
        icon_grad = QLinearGradient(icon_rect.topLeft(), icon_rect.bottomLeft())
        icon_grad.setColorAt(0.0, QColor(255, 255, 255, 30 if is_hover else 16))
        icon_grad.setColorAt(1.0, QColor(0, 0, 0, 40))
        painter.setBrush(icon_grad)
        painter.setPen(QPen(QColor(255, 255, 255, 60 if is_hover else 30), 0.8))
        painter.drawEllipse(icon_rect)

        painter.setFont(spatial_font(12))
        painter.drawText(icon_rect, Qt.AlignmentFlag.AlignCenter, self.icon)

        # 3. Draw Title & Subtitle Typography
        text_left = 44
        text_w = rect.width() - text_left - 18
        painter.setPen(QColor(240, 244, 250))
        painter.setFont(spatial_font(9, QFont.Weight.DemiBold))
        title_r = QRectF(text_left, (rect.height() - 28) / 2.0 - 1, text_w, 15)
        painter.drawText(title_r, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.title)

        painter.setPen(QColor(162, 176, 198))
        painter.setFont(spatial_font(8, QFont.Weight.Normal))
        sub_r = QRectF(text_left, (rect.height() - 28) / 2.0 + 14, text_w, 14)
        painter.drawText(sub_r, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.subtitle)

        # 4. Draw Right Arrow
        arrow_r = QRectF(rect.width() - 18, (rect.height() - 16) / 2.0, 14, 14)
        painter.setPen(self._accent if is_hover else QColor(108, 125, 147))
        painter.setFont(spatial_font(8, QFont.Weight.Bold))
        painter.drawText(arrow_r, Qt.AlignmentFlag.AlignCenter, "➔")


class SpatialCircularGlassLens(QWidget):
    """Photorealistic 3D visionOS circular glass lens widget (Ref: Image 4)."""

    clicked = pyqtSignal()

    def __init__(self, size: int = 140, accent_hex: str = "#00F2FE", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._accent = QColor(accent_hex)
        self._pulse = 0.0
        self._title = "DARKI"
        self._text = "DARKI"
        self._sub = "SPATIAL CORE"
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        # Smooth 60fps breathing idle animation
        self._angle = 0.0
        self._breathe_timer = QTimer(self)
        self._breathe_timer.setInterval(33)  # ~30fps
        self._breathe_timer.timeout.connect(self._step_breathe)
        self._breathe_timer.start()

    def _step_breathe(self):
        import math
        self._angle += 0.05
        if self._pulse < 0.05:  # only breathe when not active pulse
            self.update()

    def set_pulse(self, pulse: float):
        self._pulse = max(0.0, min(1.0, pulse))
        self.update()

    def set_accent(self, hex_code: str):
        self._accent = QColor(hex_code)
        self.update()

    def set_labels(self, title: str, sub: str):
        self._title = title
        self._sub = sub
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)

    def text(self) -> str:
        return self._text

    def paintEvent(self, event):
        import math
        painter = QPainter(self)
        idle_pulse = (math.sin(self._angle) * 0.5 + 0.5) * 0.25 if self._pulse < 0.05 else self._pulse
        paint_circular_glass_lens(
            painter,
            self.rect(),
            accent_color=self._accent,
            pulse=idle_pulse,
            title_text=self._title,
            sub_text=self._sub,
        )


class SpatialGlassFrame(QFrame):
    """High-performance visionOS frosted glass container widget with rounded squircles."""

    def __init__(
        self,
        radius: float = 18.0,
        fill_color: Optional[QColor] = None,
        border_color: Optional[QColor] = None,
        parent: Optional[QWidget] = None,
        **kwargs  # Absorbs legacy params (step, border_w, draw_grid, glow_center_frac, etc.)
    ):
        super().__init__(parent)
        self.radius = radius
        self.fill_color = _parse_spatial_color(fill_color, default_alpha=kwargs.get("alpha", 130)) if fill_color else None
        self.border_color = _parse_spatial_color(border_color, default_alpha=85) if border_color else None
        self.accent_color: Optional[QColor] = None
        self.border_w: float = float(kwargs.get("border_w", 1.0))
        if "fill_hex" in kwargs and kwargs["fill_hex"]:
            self.fill_color = _parse_spatial_color(kwargs["fill_hex"], default_alpha=kwargs.get("alpha", 130))
        if "border_hex" in kwargs and kwargs["border_hex"]:
            self.border_color = _parse_spatial_color(kwargs["border_hex"], default_alpha=95)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def set_colors(self, fill_hex: Optional[str] = None, border_hex: Optional[str] = None, alpha: int = 130):
        if fill_hex:
            self.fill_color = _parse_spatial_color(fill_hex, default_alpha=alpha)
        if border_hex:
            self.border_color = _parse_spatial_color(border_hex, default_alpha=95)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        paint_spatial_glass_panel(
            painter,
            self.rect(),
            radius=self.radius,
            fill_color=self.fill_color,
            border_color=self.border_color,
            accent_color=self.accent_color,
            border_w=self.border_w,
        )


class SpatialButton(QPushButton):
    """
    Modern Apple visionOS / Arc Browser glassmorphic pill button.
    Supports variants: 'primary', 'ghost', 'danger', 'text'.
    """

    def __init__(
        self,
        text: str = "",
        variant: str = "ghost",
        accent_hex: str = "#00F2FE",
        radius: float = 12.0,
        parent: Optional[QWidget] = None,
        **kwargs  # Absorbs legacy params (step, etc.)
    ):
        super().__init__(text, parent)
        self._variant = variant
        self._accent = accent_hex
        self._radius = radius
        self.setFont(spatial_font(10, QFont.Weight.Medium))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._apply_style()

    def set_variant(self, variant: str, accent_hex: Optional[str] = None):
        self._variant = variant
        if accent_hex:
            self._accent = accent_hex
        self._apply_style()

    def _apply_style(self):
        r = int(self._radius)
        acc = self._accent
        if self._variant == "primary":
            self.setStyleSheet(f"""
                QPushButton {{
                    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {acc}, stop:1 #0072FF);
                    color: #031525;
                    border: 1px solid rgba(255, 255, 255, 0.40);
                    border-radius: {r}px;
                    padding: 4px 12px;
                    font-weight: 600;
                }}
                QPushButton:hover {{
                    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #4FACFE, stop:1 #00F2FE);
                    border: 1px solid rgba(255, 255, 255, 0.65);
                }}
                QPushButton:pressed {{
                    background: #0072FF;
                    color: #FFFFFF;
                }}
                QPushButton:disabled {{
                    background: rgba(255, 255, 255, 0.08);
                    color: rgba(255, 255, 255, 0.35);
                    border: 1px solid rgba(255, 255, 255, 0.05);
                }}
            """)
        elif self._variant == "danger":
            self.setStyleSheet(f"""
                QPushButton {{
                    background: rgba(255, 90, 95, 0.16);
                    color: #FF5A5F;
                    border: 1px solid rgba(255, 90, 95, 0.35);
                    border-radius: {r}px;
                    padding: 4px 12px;
                    font-weight: 600;
                }}
                QPushButton:hover {{
                    background: rgba(255, 90, 95, 0.28);
                    border-color: #FF5A5F;
                    color: #FFFFFF;
                }}
                QPushButton:pressed {{
                    background: #FF5A5F;
                    color: #FFFFFF;
                }}
            """)
        elif self._variant == "ghost":
            self.setStyleSheet(f"""
                QPushButton {{
                    background: rgba(255, 255, 255, 0.05);
                    color: #D6E2F0;
                    border: 1px solid rgba(255, 255, 255, 0.10);
                    border-radius: {r}px;
                    padding: 4px 10px;
                }}
                QPushButton:hover {{
                    background: rgba(0, 242, 254, 0.12);
                    border-color: rgba(0, 242, 254, 0.40);
                    color: #FFFFFF;
                }}
                QPushButton:pressed {{
                    background: rgba(0, 242, 254, 0.20);
                }}
            """)
        else:  # text / icon
            self.setStyleSheet(f"""
                QPushButton {{
                    background: transparent;
                    color: #A2B0C6;
                    border: 1px solid transparent;
                    border-radius: {r}px;
                    padding: 3px 6px;
                }}
                QPushButton:hover {{
                    background: rgba(255, 255, 255, 0.08);
                    border-color: rgba(255, 255, 255, 0.12);
                    color: #FFFFFF;
                }}
                QPushButton:pressed {{
                    background: rgba(255, 255, 255, 0.14);
                }}
            """)


class SpatialCapsuleButton(SpatialButton):
    """Backwards-compatible alias for SpatialButton."""
    pass


class SpatialIndicator(QWidget):
    """Smooth visionOS breathing circular LED beacon."""

    def __init__(self, state: str = "on", accent_hex: str = "#00F2FE", size: int = 8, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setFixedSize(size + 10, size + 10)
        self._state = state
        self._accent = accent_hex
        self._size = size
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def set_state(self, state: str, accent_hex: Optional[str] = None):
        self._state = state
        if accent_hex:
            self._accent = accent_hex
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        center = self.rect().center()
        r = float(self._size) / 2.0
        c = QColor(self._accent if self._state != "off" else "#4A5568")

        # Soft halo glow
        if self._state in ("on", "busy"):
            glow = QRadialGradient(QPointF(center), r * 2.4)
            c_glow = QColor(c)
            c_glow.setAlpha(60 if self._state == "on" else 120)
            glow.setColorAt(0.0, c_glow)
            glow.setColorAt(1.0, QColor(0, 0, 0, 0))
            painter.setBrush(glow)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(center, int(r * 2.4), int(r * 2.4))

        # Core dot
        painter.setBrush(c)
        painter.setPen(QPen(QColor(255, 255, 255, 180), 0.8))
        painter.drawEllipse(center, int(r), int(r))


class SpatialKeycapBadge(QWidget):
    """Smoked crystal keyboard shortcut badge with guaranteed unclipped dynamic geometry."""

    def __init__(self, text: str = "ALT+SPACE", accent_hex: str = "#FF5B00", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._text = text
        self._accent = accent_hex
        self._down = False
        self.setFixedHeight(22)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._update_geometry()

    def _update_geometry(self):
        font = spatial_font(8.5, QFont.Weight.Bold)
        fm = QFontMetrics(font)
        text_w = fm.horizontalAdvance(self._text)
        self.setFixedWidth(max(56, text_w + 18))
        self.updateGeometry()

    def setText(self, text: str):
        self._text = text
        self._update_geometry()
        self.update()

    def sizeHint(self) -> QSize:
        font = spatial_font(8.5, QFont.Weight.Bold)
        fm = QFontMetrics(font)
        text_w = fm.horizontalAdvance(self._text)
        return QSize(max(56, text_w + 18), 22)

    def set_down(self, is_down: bool):
        self._down = is_down
        self.update()

    def text(self) -> str:
        return self._text

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = self.rect().adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(QRectF(rect), 5.0, 5.0)

        bg = QColor(self._accent if self._down else "#161D2B")
        if self._down:
            bg.setAlpha(220)
        else:
            bg.setAlpha(210)
        painter.fillPath(path, bg)

        # 1.0px hairline rim with top specular line
        rim = QLinearGradient(QRectF(rect).topLeft(), QRectF(rect).bottomLeft())
        rim.setColorAt(0.0, QColor(255, 255, 255, 120 if not self._down else 180))
        rim.setColorAt(1.0, QColor(255, 255, 255, 30 if not self._down else 80))
        painter.strokePath(path, QPen(rim, 1.0))

        painter.setFont(spatial_font(8.5, QFont.Weight.Bold))
        painter.setPen(QColor("#031525" if self._down else "#CBD5E1"))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self._text)


# ==============================================================================
# IRIDESCENT CHROMATIC PRISM & SMOKED CRYSTAL GLASS PRIMITIVES (2026 FLAGSHIP)
# ==============================================================================

def paint_prism_ring(
    painter: QPainter,
    center: QPointF,
    radius: float,
    angle: float,
    is_active: bool = True,
    icon: Optional[str] = None,
    is_down: bool = False,
):
    """
    Renders a 60 FPS rotating iridescent chromatic rainbow light dispersion ring
    with multi-stop radial glow and real optical glass caustic dispersion.
    """
    import math
    cx, cy = center.x(), center.y()
    r_well = radius * 0.96
    r_ring = radius * 0.74
    r_disc = radius * 0.58

    # 1. Dark recessed circular well / groove with soft inner shadow
    groove_path = QPainterPath()
    groove_path.addEllipse(center, r_well, r_well)
    groove_bg = QRadialGradient(center, r_well)
    groove_bg.setColorAt(0.0, QColor(4, 5, 8, 255))
    groove_bg.setColorAt(0.70, QColor(8, 10, 15, 255))
    groove_bg.setColorAt(0.92, QColor(14, 18, 26, 255))
    groove_bg.setColorAt(1.0, QColor(24, 30, 42, 255))
    painter.fillPath(groove_path, groove_bg)
    painter.strokePath(groove_path, QPen(QColor(255, 255, 255, 26), 1.0))

    if is_active:
        # 2. Conical Iridescent Rainbow Dispersion Gradient (Full Spectral Caustic)
        grad = QConicalGradient(center, angle)
        stops = [
            (0.00, QColor(255, 255, 255, 255)),  # White specular flare
            (0.05, QColor(255, 235, 170, 245)),  # Solar diamond glint
            (0.12, QColor(255, 120, 40, 235)),   # Amber / tangerine
            (0.22, QColor(244, 63, 130, 230)),   # Hot magenta / rose
            (0.36, QColor(168, 85, 247, 225)),   # Electric violet
            (0.50, QColor(59, 130, 246, 230)),   # Royal sapphire
            (0.64, QColor(0, 242, 254, 240)),    # Glacial ice cyan
            (0.78, QColor(16, 185, 129, 230)),   # Emerald dispersion
            (0.90, QColor(245, 158, 11, 235)),   # Golden amber
            (1.00, QColor(255, 255, 255, 255)),  # Return to specular flare
        ]
        for pos, col in stops:
            grad.setColorAt(pos, col)

        ring_path = QPainterPath()
        ring_path.addEllipse(center, r_ring, r_ring)

        # Additive Screen blend mode for vibrant optical bloom & glass caustics
        painter.save()
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Screen)

        # Layer A: Ultra-soft wide chromatic haze (dispersion halo)
        haze_w = max(7.0, radius * 0.58)
        haze_grad = QConicalGradient(center, angle)
        for pos, col in stops:
            haze_grad.setColorAt(pos, QColor(col.red(), col.green(), col.blue(), int(col.alpha() * 0.28)))
        painter.strokePath(ring_path, QPen(haze_grad, haze_w))

        # Layer B: Medium chromatic dispersion body
        body_w = max(3.8, radius * 0.32)
        body_grad = QConicalGradient(center, angle)
        for pos, col in stops:
            body_grad.setColorAt(pos, QColor(col.red(), col.green(), col.blue(), int(col.alpha() * 0.65)))
        painter.strokePath(ring_path, QPen(body_grad, body_w))

        # Layer C: Intense sharp razor caustic core line
        caustic_w = max(1.6, radius * 0.12)
        painter.strokePath(ring_path, QPen(grad, caustic_w))

        # Layer D: Multi-stop directional specular flare hot-spot with soft corona
        rad = math.radians(-angle)
        fx = cx + r_ring * math.cos(rad)
        fy = cy + r_ring * math.sin(rad)
        flare_r = max(6.0, radius * 0.45)
        flare = QRadialGradient(QPointF(fx, fy), flare_r)
        flare.setColorAt(0.00, QColor(255, 255, 255, 255))
        flare.setColorAt(0.20, QColor(255, 255, 255, 210))
        flare.setColorAt(0.45, QColor(0, 242, 254, 110))
        flare.setColorAt(0.70, QColor(168, 85, 247, 45))
        flare.setColorAt(1.00, QColor(0, 0, 0, 0))
        painter.setBrush(QBrush(flare))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(fx, fy), flare_r, flare_r)

        painter.restore()

    # 3. Inner Smoked Crystal Button Disc with refractive depth
    disc_path = QPainterPath()
    disc_path.addEllipse(center, r_disc, r_disc)
    disc_bg = QRadialGradient(QPointF(cx, cy - r_disc * 0.3), r_disc * 1.2)
    if is_down:
        disc_bg.setColorAt(0.0, QColor(22, 26, 36, 255))
        disc_bg.setColorAt(1.0, QColor(10, 12, 16, 255))
    else:
        disc_bg.setColorAt(0.0, QColor(42, 50, 68, 255))
        disc_bg.setColorAt(0.6, QColor(20, 24, 34, 255))
        disc_bg.setColorAt(1.0, QColor(12, 14, 20, 255))
    painter.fillPath(disc_path, disc_bg)

    # 1.0px Specular rim highlight arc on inner disc
    disc_rim = QLinearGradient(QPointF(cx, cy - r_disc), QPointF(cx, cy + r_disc))
    disc_rim.setColorAt(0.0, QColor(255, 255, 255, 120 if not is_down else 40))
    disc_rim.setColorAt(0.4, QColor(255, 255, 255, 40))
    disc_rim.setColorAt(1.0, QColor(255, 255, 255, 15))
    painter.strokePath(disc_path, QPen(disc_rim, 1.0))

    # 4. Center Icon or Glyph
    if icon:
        painter.setFont(spatial_font(max(8.0, radius * 0.44), QFont.Weight.Bold))
        painter.setPen(QColor("#FFFFFF" if not is_down else "#C0C8D6"))
        icon_rect = QRectF(cx - r_disc, cy - r_disc, r_disc * 2, r_disc * 2)
        painter.drawText(icon_rect, Qt.AlignmentFlag.AlignCenter, icon)


class PrismRingWidget(QWidget):
    """
    Reusable 60 FPS Rotating Iridescent Chromatic Prism Light Ring Widget.
    Renders rotating rainbow dispersion inside a dark recessed circular well.
    """
    clicked = pyqtSignal()

    def __init__(
        self,
        size: int = 36,
        icon: Optional[str] = None,
        is_spinning: bool = True,
        speed: float = 2.2,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._size = size
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._icon = icon
        self._is_spinning = is_spinning
        self._speed = speed
        self._angle = 0.0
        self._is_active = True

        self._timer = QTimer(self)
        self._timer.setInterval(16)  # ~60 FPS
        self._timer.timeout.connect(self._step)
        if self._is_spinning:
            self._timer.start()

    def _step(self):
        self._angle = (self._angle + self._speed) % 360.0
        self.update()

    def set_active(self, active: bool):
        self._is_active = active
        self._speed = 4.5 if active else 1.2
        self.update()

    def set_icon(self, icon: str):
        self._icon = icon
        self.update()

    def set_speed(self, speed: float):
        self._speed = speed

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
        else:
            super().mousePressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect())
        paint_prism_ring(
            painter=painter,
            center=rect.center(),
            radius=min(rect.width(), rect.height()) / 2.0,
            angle=self._angle,
            is_active=self._is_active,
            icon=self._icon,
            is_down=self.underMouse() and (self.rect().contains(self.mapFromGlobal(self.cursor().pos()))),
        )


class SmokedCrystalFrame(QFrame):
    """
    Smoked Crystal Glass Container:
    - Layered translucent dark glass (rgba(18, 20, 26, 0.85))
    - Soft drop shadow depth
    - 1px top-edge specular highlight (rgba(255, 255, 255, 0.16))
    - Continuous squircle curvature
    """

    def __init__(self, radius: float = 16.0, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.radius = radius
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.fill_color: Optional[QColor] = None
        self.border_color: Optional[QColor] = None

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        path = QPainterPath()
        path.addRoundedRect(rect, self.radius, self.radius)

        # Base smoked crystal glass
        if self.fill_color:
            painter.fillPath(path, self.fill_color)
        else:
            bg = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            bg.setColorAt(0.0, QColor(24, 28, 38, 225))
            bg.setColorAt(1.0, QColor(11, 13, 18, 240))
            painter.fillPath(path, bg)

        # 1px top specular hairline rim
        if self.border_color:
            painter.strokePath(path, QPen(self.border_color, 1.0))
        else:
            rim = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            rim.setColorAt(0.0, QColor(255, 255, 255, 48))
            rim.setColorAt(0.35, QColor(255, 255, 255, 18))
            rim.setColorAt(1.0, QColor(255, 255, 255, 8))
            painter.strokePath(path, QPen(rim, 1.0))


def format_markdown_html(raw: str) -> str:
    """Format markdown text into rich styled HTML with custom styling for code, bold, lists."""
    import html, re
    if not raw:
        return ""

    text = html.escape(raw)

    # Bold: **text**
    text = re.sub(r'\*\*(.+?)\*\*', r'<strong style="color: #FFFFFF; font-weight: 600;">\1</strong>', text)

    # Italic: *text* (when not a bullet)
    text = re.sub(r'(?<!\*)\*(?!\s|\*)(.+?)(?<!\s|\*)\*(?!\*)', r'<em style="color: #D4D4D8;">\1</em>', text)

    # Inline code: `code`
    text = re.sub(
        r'`([^`]+)`',
        r'<span style="background: rgba(255,255,255,0.08); border: 1px solid rgba(255,255,255,0.14); padding: 1px 5px; border-radius: 4px; font-family: Consolas, monospace; font-size: 11px; color: #38BDF8;">\1</span>',
        text,
    )

    # Bullets: lines starting with * or -
    lines = text.split('\n')
    formatted_lines = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith('* ') or stripped.startswith('- '):
            item = stripped[2:].strip()
            formatted_lines.append(f'<div style="margin-left: 10px; margin-top: 2px; margin-bottom: 2px; color: #E2E8F0;">• {item}</div>')
        else:
            formatted_lines.append(line)

    text = '<br>'.join(formatted_lines)
    return f'<div style="line-height: 1.48; font-size: 13px; color: #F4F4F6;">{text}</div>'


# ==============================================================================
# ARCHITECTURAL MONOLITH COMMUNICATOR PRIMITIVES (USTA 2026 Swiss Editorial)
# ==============================================================================

def build_communicator_path(rect: QRectF, r: float = 14.0, nd: float = 0.0, wd: float = 0.0) -> QPainterPath:
    """
    Construct the clean architectural squircle monolith:
    - 14px continuous curvature rounded corners
    - Flush rectilinear borders adhering to 1px hairline grid
    """
    path = QPainterPath()
    path.addRoundedRect(rect, r, r)
    return path


class SpatialCommunicatorFrame(QFrame):
    """
    Architectural smoked obsidian glass monolith frame:
    - Deep obsidian void background (#07080A to #0D0E13)
    - Subtle top-center Hyper-Orange atmospheric diffusion
    - 1.0px hairline graphite border with top specular highlight
    """

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._drag_pos = None

    def set_colors(self, fill_hex: Optional[str] = None, border_hex: Optional[str] = None, alpha: int = 220):
        """Preserve communicator frame interface compatibility."""
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.window().frameGeometry().topLeft()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_pos and event.buttons() & Qt.MouseButton.LeftButton:
            self.window().move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_pos = None
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        path = build_communicator_path(rect, r=14.0)

        # 1. Base Obsidian Void & Monolith Smoked Glass (translucent to allow true Windows 11 Acrylic blur)
        bg = QLinearGradient(rect.topLeft(), rect.bottomRight())
        bg.setColorAt(0.0, QColor(14, 16, 23, 185))
        bg.setColorAt(0.55, QColor(9, 10, 15, 195))
        bg.setColorAt(1.0, QColor(6, 7, 10, 205))
        painter.fillPath(path, bg)

        # 2. Subtle Monochrome Silver Specular Glow from Top-Center
        top_center = QPointF(rect.center().x(), rect.top() + 6.0)
        glow = QRadialGradient(top_center, rect.width() * 0.65)
        glow.setColorAt(0.0, QColor(255, 255, 255, 18))
        glow.setColorAt(0.6, QColor(255, 255, 255, 4))
        glow.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.fillPath(path, glow)

        # 2b. Downward Atmospheric Glow to Ground Bottom Mascot
        bottom_center = QPointF(rect.center().x(), rect.bottom() - 4.0)
        bot_glow = QRadialGradient(bottom_center, rect.width() * 0.45)
        bot_glow.setColorAt(0.0, QColor(255, 255, 255, 18))
        bot_glow.setColorAt(0.5, QColor(0, 242, 254, 12))
        bot_glow.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.fillPath(path, bot_glow)

        # 3. 1.0px Hairline Pure Silver & Specular Top-Lit Border
        rim = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        rim.setColorAt(0.0, QColor(255, 255, 255, 75))     # Pure top specular hairline
        rim.setColorAt(0.18, QColor(255, 255, 255, 28))
        rim.setColorAt(0.70, QColor(255, 255, 255, 14))
        rim.setColorAt(1.0, QColor(255, 255, 255, 30))     # Pure silver reflection
        rim_pen = QPen(rim, 1.0)
        painter.strokePath(path, rim_pen)


class SpatialCameraSensorBadge(QWidget):
    """Top-left telemetry sensor badge: minimal monospaced sys-indicator."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setFixedSize(36, 18)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(rect, 4.0, 4.0)
        painter.fillPath(path, QColor(14, 16, 23, 180))
        painter.strokePath(path, QPen(QColor(255, 255, 255, 24), 1.0))

        # Status pulse dot: monochrome silver
        painter.setBrush(QColor(240, 245, 255, 220))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(rect.center().x(), rect.center().y()), 2.5, 2.5)


class SpatialBotAvatarBadge(QWidget):
    """Organic wave blob mascot avatar badge for bot chat bubbles with harmonic contour loops and white capsule eyes."""

    def __init__(self, size: int = 26, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._size = size
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._anim_phase: float = 0.0
        self._blink_counter: int = 0
        self._blink_squish: float = 1.0

        # Lightweight 30 FPS animation timer
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._step_anim)
        self._timer.start()

    def _step_anim(self):
        self._anim_phase = (self._anim_phase + (1.0 / 60.0)) % 1.0
        self._blink_counter = (self._blink_counter + 1) % 90
        # Blink around frame 30..38
        if 30 <= self._blink_counter <= 38:
            if self._blink_counter <= 34:
                self._blink_squish = max(0.06, 1.0 - (self._blink_counter - 30) / 4.0)
            else:
                self._blink_squish = max(0.06, (self._blink_counter - 34) / 4.0)
        else:
            self._blink_squish = 1.0
        self.update()

    def _create_badge_loop(self, cx: float, cy: float, base_r: float, harmonics, phase: float, steps: int = 48) -> QPainterPath:
        import math
        path = QPainterPath()
        points = []
        base_phase = phase * (2.0 * math.pi)

        for i in range(steps):
            theta = (i / steps) * (2.0 * math.pi)
            r = base_r
            for freq, amp, p_off, speed_int in harmonics:
                r += amp * math.sin(freq * theta + p_off + speed_int * base_phase)
                r += (amp * 0.3) * math.cos((freq + 1) * theta - p_off - (speed_int * 2) * base_phase)
            px = cx + r * math.cos(theta)
            py = cy + r * math.sin(theta)
            points.append(QPointF(px, py))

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
        base_r = self._size * 0.29

        # 1. Topographic contour wave lines (Electric Orange resonance perimeter)
        contour_specs = [
            (1.24, 1.1, 140, [(2, base_r * 0.11, 0.4, 1), (3, base_r * 0.08, 1.8, -1)]),
            (1.14, 1.2, 185, [(2, base_r * 0.13, 1.2, 1), (3, base_r * 0.09, 0.5, -2)]),
            (1.06, 1.2, 220, [(2, base_r * 0.10, 2.2, 1), (4, base_r * 0.05, 0.8, 2)]),
        ]

        for r_mult, pw, a, harm in contour_specs:
            lp = self._create_badge_loop(cx, cy, base_r * r_mult, harm, self._anim_phase)
            line_col = QColor(255, 91, 0, a) if r_mult > 1.2 else QColor(245, 248, 255, a)
            pen = QPen(line_col)
            pen.setWidthF(pw)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(lp)

        # 2. Central obsidian blob
        blob_harm = [(2, base_r * 0.12, 1.5, 1), (3, base_r * 0.08, 2.8, -1)]
        bp = self._create_badge_loop(cx, cy, base_r * 0.95, blob_harm, self._anim_phase)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(7, 8, 11, 255))
        painter.drawPath(bp)

        # Sharp hairline border
        bp_pen = QPen(QColor(255, 91, 0, 160))
        bp_pen.setWidthF(1.0)
        painter.setPen(bp_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(bp)

        # 3. Pure white capsule eyes
        eye_h = base_r * 0.58 * self._blink_squish
        eye_w = max(2.0, base_r * 0.22)
        cr = min(eye_w / 2.0, eye_h / 2.0)
        spacing = base_r * 0.18

        left_x = cx - spacing / 2.0 - eye_w
        right_x = cx + spacing / 2.0
        eye_y = cy - eye_h / 2.0

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, 255))
        painter.drawRoundedRect(QRectF(left_x, eye_y, eye_w, eye_h), cr, cr)
        painter.drawRoundedRect(QRectF(right_x, eye_y, eye_w, eye_h), cr, cr)


class SpatialWaveformPill(QWidget):
    """Interactive Electric Orange audio waveform pill displaying live pulsing RMS levels."""

    clicked = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setFixedSize(48, 26)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._rms_level: float = 0.25
        self._anim_phase: float = 0.0

        self._timer = QTimer(self)
        self._timer.setInterval(45)
        self._timer.timeout.connect(self._animate_bars)
        self._timer.start()

    def set_audio_level(self, level: float):
        self._rms_level = max(0.15, min(1.0, float(level)))

    def _animate_bars(self):
        self._anim_phase += 0.18
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
        else:
            super().mousePressEvent(event)

    def paintEvent(self, event):
        import math
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)

        # Smoked crystal pill background
        path = QPainterPath()
        path.addRoundedRect(rect, 12.0, 12.0)
        bg = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        bg.setColorAt(0.0, QColor(24, 28, 38, 220))
        bg.setColorAt(1.0, QColor(10, 12, 16, 240))
        painter.fillPath(path, bg)

        # 1px top specular hairline
        rim = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        rim.setColorAt(0.0, QColor(255, 255, 255, 60))
        rim.setColorAt(0.5, QColor(255, 91, 0, 70))
        rim.setColorAt(1.0, QColor(0, 242, 254, 40))
        painter.strokePath(path, QPen(rim, 1.0))

        # 7 animated vertical equalizer bars with dynamic chromatic gradient
        num_bars = 7
        total_w = rect.width() - 14.0
        bar_w = 2.2
        spacing = (total_w - (num_bars * bar_w)) / (num_bars - 1)
        start_x = rect.left() + 7.0
        cy = rect.center().y()

        bar_colors = [
            QColor(0, 242, 254),    # Cyan
            QColor(56, 189, 248),   # Sky
            QColor(168, 85, 247),   # Violet
            QColor(236, 72, 153),   # Magenta
            QColor(255, 91, 0),     # Orange
            QColor(245, 158, 11),   # Amber
            QColor(16, 185, 129),   # Emerald
        ]
        painter.setPen(Qt.PenStyle.NoPen)

        for i in range(num_bars):
            wave = (math.sin(self._anim_phase + (i * 0.9)) + 1.0) * 0.5
            height = 4.0 + (wave * 13.0 * self._rms_level)
            bx = start_x + (i * (bar_w + spacing))
            by = cy - (height / 2.0)
            painter.setBrush(bar_colors[i % len(bar_colors)])
            painter.drawRoundedRect(QRectF(bx, by, bar_w, height), 1.0, 1.0)


class SpatialSendPill(QPushButton):
    """Iconic glowing Hyper-Orange capsule SEND button."""

    def __init__(self, text: str = "SEND", parent: Optional[QWidget] = None):
        super().__init__(text, parent)
        self.setFixedSize(68, 28)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFont(spatial_font(9, QFont.Weight.Bold))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)

        path = QPainterPath()
        path.addRoundedRect(rect, 13.0, 13.0)

        # Pure Monochrome Smoked Crystal Gradient (zero orange)
        grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
        if self.isDown():
            grad.setColorAt(0.0, QColor(36, 42, 54, 255))
            grad.setColorAt(1.0, QColor(20, 24, 32, 255))
        elif self.underMouse():
            grad.setColorAt(0.0, QColor(64, 74, 94, 255))
            grad.setColorAt(1.0, QColor(38, 44, 58, 255))
        else:
            grad.setColorAt(0.0, QColor(46, 54, 70, 245))
            grad.setColorAt(1.0, QColor(24, 28, 38, 245))

        painter.fillPath(path, grad)

        # 1px crisp specular top-edge rim
        rim = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        rim.setColorAt(0.0, QColor(255, 255, 255, 220 if self.underMouse() else 140))
        rim.setColorAt(0.4, QColor(255, 255, 255, 60))
        rim.setColorAt(1.0, QColor(255, 255, 255, 20))
        painter.strokePath(path, QPen(rim, 1.0))

        # Text with subtle drop shadow
        painter.setFont(self.font())
        txt = self.text()
        display_txt = "SEND →" if txt == "SEND" else txt
        painter.setPen(QColor(0, 0, 0, 90))
        painter.drawText(rect.translated(0, 1), Qt.AlignmentFlag.AlignCenter, display_txt)
        painter.setPen(QColor("#FFFFFF"))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, display_txt)


class SpatialMiniToggle(QWidget):
    """Subtle frosted glass miniature toggle slider switch."""

    toggled = pyqtSignal(bool)

    def __init__(self, checked: bool = True, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setFixedSize(30, 16)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._checked = checked

    def text(self) -> str:
        return "Voice Mode"

    def setText(self, text: str):
        pass

    def set_variant(self, *args, **kwargs):
        pass

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._checked = not self._checked
            self.toggled.emit(self._checked)
            self.update()
            event.accept()
        else:
            super().mousePressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)

        path = QPainterPath()
        path.addRoundedRect(rect, 7.0, 7.0)

        bg = QColor(255, 91, 0, 50 if self._checked else 18)
        painter.fillPath(path, bg)
        painter.strokePath(path, QPen(QColor(255, 91, 0, 140 if self._checked else 45), 0.8))

        # Knob
        kx = rect.right() - 12.0 if self._checked else rect.left() + 2.0
        knob_rect = QRectF(kx, rect.top() + 1.5, 10.0, 10.0)
        k_color = QColor(255, 91, 0, 245 if self._checked else 90)
        painter.setBrush(k_color)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(knob_rect)

