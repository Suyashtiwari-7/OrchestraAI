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
from PyQt6.QtCore import Qt, QRect, QRectF, QPointF, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PyQt6.QtWidgets import QFrame, QPushButton, QWidget

SPATIAL_PALETTE: Dict[str, str] = {
    "bg": "#080A0F",
    "panel": "rgba(14, 20, 32, 0.22)",
    "glass": "rgba(18, 26, 42, 0.26)",
    "ink": "#F0F4FA",
    "ink_2": "#A2B0C6",
    "ink_3": "#6C7D93",
    "ink_muted": "#A2B0C6",
    "ink_subtle": "#6C7D93",
    "accent": "#00F2FE",
    "accent_hi": "#4FACFE",
    "accent_mid": "#0072FF",
    "accent_deep": "#0A192F",
    "accent_ink": "#021B24",
    "line": "rgba(255, 255, 255, 0.12)",
    "line_hi": "rgba(255, 255, 255, 0.28)",
    "line_hot": "rgba(0, 242, 254, 0.65)",
    "danger": "#FF5A5F",
    "danger_bg": "rgba(255, 90, 95, 0.18)",
    "border_specular": "rgba(255, 255, 255, 0.45)",
    "border_subtle": "rgba(255, 255, 255, 0.16)",
    "shadow_color": "rgba(0, 0, 0, 0.65)",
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
        self.setFixedHeight(58)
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
    """visionOS keyboard shortcut badge with frosted glass look."""

    def __init__(self, text: str = "ALT+S", accent_hex: str = "#00F2FE", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._text = text
        self._accent = accent_hex
        self._down = False
        self.setFixedHeight(22)
        self.setMinimumWidth(48)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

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
        path.addRoundedRect(QRectF(rect), 6.0, 6.0)

        bg = QColor(self._accent if self._down else "#161D2B")
        if self._down:
            bg.setAlpha(200)
        painter.fillPath(path, bg)

        pen = QPen(QColor(255, 255, 255, 70) if not self._down else QColor(self._accent), 1.0)
        painter.strokePath(path, pen)

        painter.setFont(spatial_font(8, QFont.Weight.Bold))
        painter.setPen(QColor("#031525" if self._down else "#A2B0C6"))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self._text)


# ==============================================================================
# SCULPTED COMMUNICATOR PRIMITIVES (Ref: User Reference Image)
# ==============================================================================

def build_communicator_path(rect: QRectF, r: float = 26.0, nd: float = 14.0, wd: float = 14.0) -> QPainterPath:
    """
    Construct the iconic sculpted communicator silhouette:
    - Symmetrical top and bottom recessed central notches
    - Ergonomic inward waist scoops along left and right flanks
    - Ultra-smooth anti-aliased fillets at all four shoulders
    """
    path = QPainterPath()
    w, h = rect.width(), rect.height()
    x0, y0 = rect.left(), rect.top()
    x1, y1 = rect.right(), rect.bottom()
    cx = (x0 + x1) / 2.0
    half_nw = w * 0.18

    # Start at top edge after top-left fillet
    path.moveTo(x0 + r, y0)

    # Top edge into recessed notch
    notch_left = cx - half_nw
    notch_right = cx + half_nw
    path.lineTo(notch_left - 10.0, y0)
    path.cubicTo(notch_left - 2.0, y0, notch_left + 4.0, y0 + nd, notch_left + 16.0, y0 + nd)
    path.lineTo(notch_right - 16.0, y0 + nd)
    path.cubicTo(notch_right - 4.0, y0 + nd, notch_right + 2.0, y0, notch_right + 10.0, y0)
    path.lineTo(x1 - r, y0)
    path.quadTo(x1, y0, x1, y0 + r)

    # Right edge into ergonomic waist scoop
    w_top = y0 + h * 0.32
    w_bot = y0 + h * 0.68
    w_mid = (w_top + w_bot) / 2.0
    path.lineTo(x1, w_top - 8.0)
    path.cubicTo(x1, w_top + 10.0, x1 - wd, w_mid - 28.0, x1 - wd, w_mid)
    path.cubicTo(x1 - wd, w_mid + 28.0, x1, w_bot - 10.0, x1, w_bot + 8.0)
    path.lineTo(x1, y1 - r)
    path.quadTo(x1, y1, x1 - r, y1)

    # Bottom edge into recessed bottom notch
    path.lineTo(notch_right + 10.0, y1)
    path.cubicTo(notch_right + 2.0, y1, notch_right - 4.0, y1 - nd, notch_right - 16.0, y1 - nd)
    path.lineTo(notch_left + 16.0, y1 - nd)
    path.cubicTo(notch_left + 4.0, y1 - nd, notch_left - 2.0, y1, notch_left - 10.0, y1)
    path.lineTo(x0 + r, y1)
    path.quadTo(x0, y1, x0, y1 - r)

    # Left edge into ergonomic waist scoop
    path.lineTo(x0, w_bot + 8.0)
    path.cubicTo(x0, w_bot - 10.0, x0 + wd, w_mid + 28.0, x0 + wd, w_mid)
    path.cubicTo(x0 + wd, w_mid - 28.0, x0, w_top + 10.0, x0, w_top - 8.0)
    path.lineTo(x0, y0 + r)
    path.quadTo(x0, y0, x0 + r, y0)

    path.closeSubpath()
    return path


class SpatialCommunicatorFrame(QFrame):
    """
    Photorealistic frosted communicator frame with ergonomic scoops,
    anisotropic cyan/amber dual-tone specular lighting, and corner star sparkle.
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
        rect = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        path = build_communicator_path(rect, r=26.0, nd=14.0, wd=14.0)

        # 1. Base Smoked Obsidian Glass
        bg = QLinearGradient(rect.topLeft(), rect.bottomRight())
        bg.setColorAt(0.0, QColor(16, 22, 34, 215))
        bg.setColorAt(0.48, QColor(10, 14, 22, 228))
        bg.setColorAt(1.0, QColor(8, 10, 16, 240))
        painter.fillPath(path, bg)

        # 2. Chromatic Ambient Diffusions
        # Top-left electric cyan glow
        cyan_glow = QRadialGradient(rect.topLeft(), rect.width() * 0.75)
        cyan_glow.setColorAt(0.0, QColor(0, 242, 254, 38))
        cyan_glow.setColorAt(0.65, QColor(0, 242, 254, 0))
        painter.fillPath(path, cyan_glow)

        # Bottom-right sunset amber/copper glow
        amber_glow = QRadialGradient(rect.bottomRight(), rect.width() * 0.75)
        amber_glow.setColorAt(0.0, QColor(245, 158, 11, 35))
        amber_glow.setColorAt(0.65, QColor(245, 158, 11, 0))
        painter.fillPath(path, amber_glow)

        # 3. Soft outer ambient rim glow
        glow_pen = QPen(QColor(0, 242, 254, 45), 3.0)
        painter.strokePath(path, glow_pen)

        # 4. Anisotropic Dual-Tone Specular Rim (Cyan top-left -> Amber bottom-right)
        rim = QLinearGradient(rect.topLeft(), rect.bottomRight())
        rim.setColorAt(0.0, QColor(0, 242, 254, 220))     # Electric Cyan
        rim.setColorAt(0.38, QColor(56, 189, 248, 140))
        rim.setColorAt(0.55, QColor(245, 158, 11, 140))
        rim.setColorAt(1.0, QColor(245, 158, 11, 230))    # Sunset Amber
        rim_pen = QPen(rim, 1.4)
        painter.strokePath(path, rim_pen)

        # 5. Bottom-Right Specular Star Sparkle (✦)
        sp_x = rect.right() - 22.0
        sp_y = rect.bottom() - 22.0
        sparkle_grad = QRadialGradient(QPointF(sp_x, sp_y), 12.0)
        sparkle_grad.setColorAt(0.0, QColor(255, 255, 255, 230))
        sparkle_grad.setColorAt(0.4, QColor(254, 215, 170, 160))
        sparkle_grad.setColorAt(1.0, QColor(245, 158, 11, 0))

        painter.setBrush(sparkle_grad)
        painter.setPen(Qt.PenStyle.NoPen)
        # 4-point diamond star
        sp_path = QPainterPath()
        sp_path.moveTo(sp_x, sp_y - 8.0)
        sp_path.quadTo(sp_x, sp_y, sp_x + 8.0, sp_y)
        sp_path.quadTo(sp_x, sp_y, sp_x, sp_y + 8.0)
        sp_path.quadTo(sp_x, sp_y, sp_x - 8.0, sp_y)
        sp_path.quadTo(sp_x, sp_y, sp_x, sp_y - 8.0)
        sp_path.closeSubpath()
        painter.fillPath(sp_path, sparkle_grad)


class SpatialCameraSensorBadge(QWidget):
    """Top-left dual-sensor array: ambient pinhole sensor + multi-element camera aperture."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setFixedSize(36, 18)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # 1. Pinhole Ambient Sensor Dot (left)
        p_x, p_y = 6.0, 9.0
        painter.setBrush(QColor(10, 14, 20, 220))
        painter.setPen(QPen(QColor(255, 255, 255, 60), 0.6))
        painter.drawEllipse(QPointF(p_x, p_y), 2.5, 2.5)

        # 2. 3D Camera Aperture Lens (right)
        c_x, c_y = 22.0, 9.0
        # Outer bezel
        painter.setBrush(QColor(8, 10, 14, 240))
        painter.setPen(QPen(QColor(56, 189, 248, 90), 1.0))
        painter.drawEllipse(QPointF(c_x, c_y), 6.5, 6.5)

        # Inner lens aperture with optical violet/cyan reflection
        lens_grad = QRadialGradient(QPointF(c_x - 1.5, c_y - 1.5), 5.0)
        lens_grad.setColorAt(0.0, QColor(168, 85, 247, 180))  # Anti-reflective violet
        lens_grad.setColorAt(0.5, QColor(6, 182, 212, 140))   # Cyan ring
        lens_grad.setColorAt(1.0, QColor(2, 6, 12, 240))
        painter.setBrush(lens_grad)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(QPointF(c_x, c_y), 4.5, 4.5)

        # Specular glint dot
        painter.setBrush(QColor(255, 255, 255, 220))
        painter.drawEllipse(QPointF(c_x - 1.8, c_y - 1.8), 1.0, 1.0)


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

        # 1. Topographic contour wave lines
        contour_specs = [
            (1.24, 1.1, 130, [(2, base_r * 0.11, 0.4, 1), (3, base_r * 0.08, 1.8, -1)]),
            (1.14, 1.2, 175, [(2, base_r * 0.13, 1.2, 1), (3, base_r * 0.09, 0.5, -2)]),
            (1.06, 1.2, 210, [(2, base_r * 0.10, 2.2, 1), (4, base_r * 0.05, 0.8, 2)]),
        ]

        for r_mult, pw, a, harm in contour_specs:
            lp = self._create_badge_loop(cx, cy, base_r * r_mult, harm, self._anim_phase)
            pen = QPen(QColor(235, 242, 255, a))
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

        # Sharp border
        bp_pen = QPen(QColor(215, 225, 240, 180))
        bp_pen.setWidthF(1.2)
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
    """Interactive amber/orange audio waveform pill displaying live pulsing RMS levels."""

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

        # Capsule background
        path = QPainterPath()
        path.addRoundedRect(rect, 12.0, 12.0)
        bg = QColor(245, 158, 11, 35)
        painter.fillPath(path, bg)

        border_pen = QPen(QColor(245, 158, 11, 115), 1.0)
        painter.strokePath(path, border_pen)

        # 7 animated vertical bars with amber-to-orange gradient
        num_bars = 7
        total_w = rect.width() - 14.0
        bar_w = 2.2
        spacing = (total_w - (num_bars * bar_w)) / (num_bars - 1)
        start_x = rect.left() + 7.0
        cy = rect.center().y()

        bar_grad = QLinearGradient(QPointF(0, rect.top()), QPointF(0, rect.bottom()))
        bar_grad.setColorAt(0.0, QColor(251, 146, 60, 240))
        bar_grad.setColorAt(1.0, QColor(245, 158, 11, 240))
        painter.setBrush(bar_grad)
        painter.setPen(Qt.PenStyle.NoPen)

        for i in range(num_bars):
            wave = (math.sin(self._anim_phase + (i * 0.9)) + 1.0) * 0.5
            height = 4.0 + (wave * 12.0 * self._rms_level)
            bx = start_x + (i * (bar_w + spacing))
            by = cy - (height / 2.0)
            painter.drawRoundedRect(QRectF(bx, by, bar_w, height), 1.0, 1.0)


class SpatialSendPill(QPushButton):
    """Iconic glowing sunset amber-to-orange gradient pill SEND button."""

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

        # Amber to Orange Sunset Gradient Fill
        grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
        if self.isDown():
            grad.setColorAt(0.0, QColor(217, 119, 6, 240))
            grad.setColorAt(1.0, QColor(194, 65, 12, 240))
        elif self.underMouse():
            grad.setColorAt(0.0, QColor(251, 191, 36, 255))
            grad.setColorAt(1.0, QColor(249, 115, 22, 255))
        else:
            grad.setColorAt(0.0, QColor(245, 158, 11, 245))
            grad.setColorAt(1.0, QColor(234, 88, 12, 245))

        painter.fillPath(path, grad)

        # Specular rim
        rim_color = QColor(255, 255, 255, 140 if not self.underMouse() else 210)
        painter.strokePath(path, QPen(rim_color, 1.0))

        # Text
        painter.setFont(self.font())
        painter.setPen(QColor("#1A0C02" if not self.isDown() else "#FFFFFF"))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.text())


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

        bg = QColor(245, 158, 11, 40 if self._checked else 18)
        painter.fillPath(path, bg)
        painter.strokePath(path, QPen(QColor(245, 158, 11, 110 if self._checked else 45), 0.8))

        # Knob
        kx = rect.right() - 12.0 if self._checked else rect.left() + 2.0
        knob_rect = QRectF(kx, rect.top() + 1.5, 10.0, 10.0)
        k_color = QColor(245, 158, 11, 230 if self._checked else 90)
        painter.setBrush(k_color)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(knob_rect)

