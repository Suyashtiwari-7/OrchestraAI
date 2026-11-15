"""
OrchestraAI — Multi-Monitor & High-DPI Geometry Utilities
==========================================================
Ensures accurate widget placement, screen capture cropping, and visual
overlays across mixed-DPI (100%, 125%, 150%, 200%) multi-display setups.
"""

from typing import Tuple
from PyQt6.QtCore import QPoint, QRect, QSize
from PyQt6.QtWidgets import QApplication


API_BASE = "http://127.0.0.1:8000"


def get_screen_for_point(global_pos: QPoint):
    """Return the QScreen containing global_pos, falling back to primary screen."""
    app = QApplication.instance()
    if not app:
        return None
    return QApplication.screenAt(global_pos) or QApplication.primaryScreen()


def get_virtual_desktop_geometry() -> QRect:
    """Return combined logical geometry spanning all connected monitors."""
    app = QApplication.instance()
    if not app or not QApplication.primaryScreen():
        return QRect(0, 0, 1920, 1080)
    return QApplication.primaryScreen().virtualGeometry()


def get_screen_dpr(global_pos: QPoint) -> float:
    """Return the Windows DPI scale factor (e.g. 1.0, 1.25, 1.5) for the display at global_pos."""
    screen = get_screen_for_point(global_pos)
    if not screen:
        return 1.0
    try:
        return max(0.5, float(screen.devicePixelRatio()))
    except Exception:
        return 1.0


def logical_rect_to_physical(rect: QRect, screen_origin_logical: QPoint, dpr: float) -> Tuple[int, int, int, int]:
    """Convert a Qt logical QRect relative to a display into physical pixel coordinates."""
    dx = rect.x() - screen_origin_logical.x()
    dy = rect.y() - screen_origin_logical.y()
    phys_x = int(round((screen_origin_logical.x() + dx) * dpr))
    phys_y = int(round((screen_origin_logical.y() + dy) * dpr))
    phys_w = max(1, int(round(rect.width() * dpr)))
    phys_h = max(1, int(round(rect.height() * dpr)))
    return phys_x, phys_y, phys_x + phys_w, phys_y + phys_h


def physical_rect_to_logical(left: int, top: int, right: int, bottom: int, dpr: float) -> QRect:
    """Convert physical Win32/UIA bounding rect into Qt logical QRect."""
    scale = dpr if dpr > 0 else 1.0
    lx = int(round(left / scale))
    ly = int(round(top / scale))
    lw = max(1, int(round((right - left) / scale)))
    lh = max(1, int(round((bottom - top) / scale)))
    return QRect(lx, ly, lw, lh)


def clamp_to_available_geometry(pos: QPoint, size: QSize, margin: int = 8) -> QPoint:
    """Clamp a window top-left position safely inside the target monitor's work area."""
    screen = get_screen_for_point(QPoint(pos.x() + size.width() // 2, pos.y() + size.height() // 2))
    if not screen:
        return pos
    geom = screen.availableGeometry()
    clamped_x = max(geom.left() + margin, min(pos.x(), geom.right() - size.width() - margin))
    clamped_y = max(geom.top() + margin, min(pos.y(), geom.bottom() - size.height() - margin))
    return QPoint(clamped_x, clamped_y)

