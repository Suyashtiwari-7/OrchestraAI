"""
OrchestraAI — Permanent Click-Through Cyber-HUD Canvas & Guide Sibling Controls
===============================================================================
Split-window desktop canvas architecture (never traps clicks underneath):
  1. `DesktopCanvasOverlay`: permanent click-through (`WindowTransparentForInput` +
     `WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE`) fullscreen overlay
     excluded from captures via `WDA_EXCLUDEFROMCAPTURE`. Renders:
       - `Alt+S` live cursor trail & closed-loop Circle-to-Ask snap glow
       - Walkthrough dim (`rgba(3, 14, 16, 0.62)`) + 24px 4x4 Bayer spotlight cutout
       - Hand-wobbled focus ring/bracket/arrow + `[N]` stepped badge + 12-candidate
         collision-avoiding label chip + quadratic Bezier ghost cursor glide
  2. `GuideCaptionPill` & `ClearAllPill`: compact topmost clickable sibling sub-windows
     hosting `"Done / Next ->"`, `"✕ Stop"`, and `"Clear all · N"` controls cleanly.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
import io
import math
import os
import sys
import time
from typing import Any, List, Optional, Sequence, Tuple

from PyQt6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QCursor,
    QGuiApplication,
    QPainter,
    QPainterPath,
    QPen,
)
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from .dpi_utils import (
    clamp_to_available_geometry,
    get_screen_dpr,
    get_screen_for_point,
    get_virtual_desktop_geometry,
    logical_rect_to_physical,
)
from .pixel_theme import (
    BAYER_4X4,
    DEFAULT_PALETTE,
    PixelButton,
    PixelFrame,
    display_font,
    ensure_cyber_fonts_loaded,
    mono_font,
    paint_dual_pass_path,
    paint_stepped_panel,
    stepped_polygon_region,
    temporary_capture_exclusion,
)


# =============================================================================
# Closed-Loop Circle-to-Ask Geometry & Composite Helpers
# =============================================================================
MIN_START_MOVEMENT_PX = 6.0
MIN_LOOP_POINTS_GAP = 10
MAX_END_RETURN_DIST_PX = 22.0
MIN_POLYLINE_LEN_PX = 110.0
MIN_BBOX_DIM_PX = 26.0
MIN_AREA_RATIO = 0.30


@dataclass(frozen=True)
class LoopDetectionResult:
    is_loop: bool
    loop_points: Tuple[Tuple[float, float], ...]
    bbox: Tuple[float, float, float, float]  # (x, y, w, h)
    polyline_len: float
    area_ratio: float
    closure_dist: float


def _to_xy_tuple(pt: Any) -> Tuple[float, float]:
    if isinstance(pt, (QPoint, QPointF)):
        return float(pt.x()), float(pt.y())
    return float(pt[0]), float(pt[1])


def shoelace_area(points: Sequence[Tuple[float, float]]) -> float:
    """Signed shoelace polygon area; caller takes `abs(...)`."""
    n = len(points)
    if n < 3:
        return 0.0
    acc = 0.0
    for i in range(n):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % n]
        acc += x1 * y2 - x2 * y1
    return 0.5 * acc


def _polyline_length(points: Sequence[Tuple[float, float]]) -> float:
    total = 0.0
    for i in range(1, len(points)):
        dx = points[i][0] - points[i - 1][0]
        dy = points[i][1] - points[i - 1][1]
        total += math.hypot(dx, dy)
    return total


def _check_slice_is_loop(pts: List[Tuple[float, float]]) -> Optional[LoopDetectionResult]:
    if len(pts) < MIN_LOOP_POINTS_GAP + 1:
        return None
    end_x, end_y = pts[-1]
    start_x, start_y = pts[0]
    closure_dist = math.hypot(end_x - start_x, end_y - start_y)
    if closure_dist > MAX_END_RETURN_DIST_PX:
        return None

    # Confirm initial cursor excursion was >= 6px from start so resting jitter fails cleanly
    max_excursion = max(math.hypot(px - start_x, py - start_y) for px, py in pts)
    if max_excursion < MIN_START_MOVEMENT_PX:
        return None

    poly_len = _polyline_length(pts)
    if poly_len < MIN_POLYLINE_LEN_PX:
        return None

    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    w = max_x - min_x
    h = max_y - min_y
    if w < MIN_BBOX_DIM_PX or h < MIN_BBOX_DIM_PX:
        return None

    bbox_area = max(1.0, w * h)
    area_ratio = abs(shoelace_area(pts)) / bbox_area
    if area_ratio < MIN_AREA_RATIO:
        return None

    return LoopDetectionResult(
        is_loop=True,
        loop_points=tuple(pts),
        bbox=(min_x, min_y, w, h),
        polyline_len=poly_len,
        area_ratio=area_ratio,
        closure_dist=closure_dist,
    )


def detect_closed_loop(raw_points: Sequence[Any]) -> LoopDetectionResult:
    """
    Evaluate whether cursor motion forms a valid closed loop under strict geometry:
      - >= 6px start excursion
      - >= 10 points gap between loop start & closure point
      - end returns within 22px of loop start
      - polyline >= 110px
      - bbox >= 26x26px
      - |shoelaceArea| / bboxArea >= 0.30
    Checks full trajectory first, then tolerates a short lead-in tail by scanning
    earlier anchor points i where `(len - 1 - i) >= 10`.
    """
    pts = [_to_xy_tuple(p) for p in (raw_points or ())]
    if len(pts) < MIN_LOOP_POINTS_GAP + 1:
        return LoopDetectionResult(False, tuple(pts), (0.0, 0.0, 0.0, 0.0), _polyline_length(pts), 0.0, 9999.0)

    # First check from index 0
    best = _check_slice_is_loop(pts)
    if best is not None:
        return best

    # Scan candidate start indices to allow a short lead-in stroke before circling
    max_start = len(pts) - (MIN_LOOP_POINTS_GAP + 1)
    for start_idx in range(1, max_start + 1):
        sub = pts[start_idx:]
        res = _check_slice_is_loop(sub)
        if res is not None:
            return res

    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    w = max_x - min_x
    h = max_y - min_y
    return LoopDetectionResult(
        is_loop=False,
        loop_points=tuple(pts),
        bbox=(min_x, min_y, w, h),
        polyline_len=_polyline_length(pts),
        area_ratio=abs(shoelace_area(pts)) / max(1.0, w * h) if w > 0 and h > 0 else 0.0,
        closure_dist=math.hypot(pts[-1][0] - pts[0][0], pts[-1][1] - pts[0][1]),
    )


def composite_loop_on_image(
    pil_image,
    local_points: Sequence[Tuple[float, float]],
    core_hex: str = DEFAULT_PALETTE["accent"],
    rim_hex: str = DEFAULT_PALETTE["accent_deep"],
):
    """Composite the 2-pass phosphor loop onto a cropped PIL image cleanly before sending to Vision."""
    from PIL import Image, ImageDraw

    if len(local_points) < 2:
        return pil_image

    base = pil_image.convert("RGBA")
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    rim_c = QColor(rim_hex)
    core_c = QColor(core_hex)
    pts_closed = list(local_points)
    if len(pts_closed) >= 3:
        pts_closed.append(pts_closed[0])

    # Outer rim & soft glow pass
    draw.line(pts_closed, fill=(core_c.red(), core_c.green(), core_c.blue(), 80), width=11, joint="curve")
    draw.line(pts_closed, fill=(rim_c.red(), rim_c.green(), rim_c.blue(), 230), width=7, joint="curve")
    # Crisp bright neon core pass
    draw.line(pts_closed, fill=(core_c.red(), core_c.green(), core_c.blue(), 255), width=3, joint="curve")

    combined = Image.alpha_composite(base, overlay).convert("RGB")
    return combined


def capture_loop_region_base64(
    loop_points: Sequence[Tuple[float, float]],
    bbox: Tuple[float, float, float, float],
    pad_px: int = 48,
    max_edge: int = 1568,
    accent_hex: str = DEFAULT_PALETTE["accent"],
) -> Optional[str]:
    """
    DPI-aware desktop crop around the circled region (+48px padding), compositing
    the 2-pass glowing loop directly onto the cropped PNG (HUD hidden via WDA).
    """
    from PIL import Image, ImageGrab

    bx, by, bw, bh = bbox
    cx = int(round(bx + bw / 2.0))
    cy = int(round(by + bh / 2.0))
    center_pt = QPoint(cx, cy)

    screen = get_screen_for_point(center_pt)
    v_geom = get_virtual_desktop_geometry()
    s_geom = screen.geometry() if screen else v_geom
    dpr = get_screen_dpr(center_pt)

    logical_crop = QRect(
        int(math.floor(bx - pad_px)),
        int(math.floor(by - pad_px)),
        int(math.ceil(bw + pad_px * 2)),
        int(math.ceil(bh + pad_px * 2)),
    )
    # Clamp logical crop to monitor/virtual desktop bounds
    bounds = s_geom if screen and s_geom.intersects(logical_crop) else v_geom
    logical_crop = logical_crop.intersected(bounds)
    if logical_crop.width() < 16 or logical_crop.height() < 16:
        return None

    origin = screen.geometry().topLeft() if screen else v_geom.topLeft()
    phys_l, phys_t, phys_r, phys_b = logical_rect_to_physical(logical_crop, origin, dpr)

    with temporary_capture_exclusion():
        try:
            grab = ImageGrab.grab(bbox=(phys_l, phys_t, phys_r, phys_b), all_screens=True)
        except Exception:
            # Fallback: full virtual desktop grab + physical slice
            try:
                full = ImageGrab.grab(all_screens=True)
                grab = full.crop((
                    max(0, phys_l),
                    max(0, phys_t),
                    min(full.width, phys_r),
                    min(full.height, phys_b),
                ))
            except Exception:
                return None

    # Map logical loop points into cropped image pixel coordinates
    local_pts: List[Tuple[float, float]] = []
    for lx, ly in loop_points:
        px = (lx - logical_crop.x()) * dpr
        py = (ly - logical_crop.y()) * dpr
        local_pts.append((px, py))

    composited = composite_loop_on_image(
        grab,
        local_pts,
        core_hex=accent_hex,
        rim_hex=DEFAULT_PALETTE["accent_deep"],
    )

    if max(composited.width, composited.height) > max_edge:
        scale = max_edge / float(max(composited.width, composited.height))
        new_size = (max(1, int(round(composited.width * scale))), max(1, int(round(composited.height * scale))))
        composited = composited.resize(new_size, Image.Resampling.LANCZOS)

    buf = io.BytesIO()
    composited.save(buf, format="PNG", optimize=True)
    return base64.b64encode(buf.getvalue()).decode("ascii")


# =============================================================================
# Clickable Sibling Controls (Always Clickable While Fullscreen Canvas Clicks Through)
# =============================================================================
class GuideCaptionPill(QWidget):
    """Topmost clickable Cyber-HUD caption bar (`max 720px`) with Next & Stop controls."""

    next_clicked = pyqtSignal()
    stop_clicked = pyqtSignal()

    def __init__(self, accent_hex: str = DEFAULT_PALETTE["accent"], parent=None):
        super().__init__(parent)
        ensure_cyber_fonts_loaded()
        self._accent = accent_hex or DEFAULT_PALETTE["accent"]
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMaximumWidth(720)
        self.setMinimumWidth(360)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.frame = PixelFrame(
            self,
            step=2,
            border_w=2,
            fill_hex=DEFAULT_PALETTE["panel"],
            border_hex=self._accent,
            draw_grid=True,
        )
        fl = QHBoxLayout(self.frame)
        fl.setContentsMargins(14, 10, 12, 10)
        fl.setSpacing(10)

        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        self.step_lbl = QLabel("STEP 1 OF 1")
        self.step_lbl.setFont(display_font(10, 850))
        self.step_lbl.setStyleSheet(f"color: {self._accent}; background: transparent;")
        self.caption_lbl = QLabel("")
        self.caption_lbl.setFont(mono_font(9))
        self.caption_lbl.setWordWrap(True)
        self.caption_lbl.setStyleSheet(f"color: {DEFAULT_PALETTE['ink']}; background: transparent;")
        text_col.addWidget(self.step_lbl)
        text_col.addWidget(self.caption_lbl)

        self.next_btn = PixelButton("Done / Next →", variant="primary", accent_hex=self._accent, step=2, parent=self.frame)
        self.next_btn.setFixedHeight(30)
        self.next_btn.setMinimumWidth(124)
        self.next_btn.clicked.connect(self.next_clicked.emit)

        self.stop_btn = PixelButton("✕ Stop", variant="danger", step=2, parent=self.frame)
        self.stop_btn.setFixedSize(78, 30)
        self.stop_btn.clicked.connect(self.stop_clicked.emit)

        fl.addLayout(text_col, 1)
        fl.addWidget(self.next_btn)
        fl.addWidget(self.stop_btn)
        root.addWidget(self.frame)

    def set_step(self, step_num: int, total_steps: int, caption: str, wait_mode: str = "click", accent_hex: Optional[str] = None):
        if accent_hex:
            self._accent = accent_hex
            self.frame.set_colors(border_hex=self._accent)
            self.step_lbl.setStyleSheet(f"color: {self._accent}; background: transparent;")
            self.next_btn.set_variant("primary", accent_hex=self._accent)
        hint = "click target or Next" if wait_mode == "click" else ("hover target or Next" if wait_mode == "hover" else "press Next")
        self.step_lbl.setText(f"GUIDE // STEP {step_num} OF {max(1, total_steps)}  ·  {hint.upper()}")
        self.caption_lbl.setText(caption or "")
        self.adjustSize()
        self._position_on_active_screen()

    def _position_on_active_screen(self):
        screen = get_screen_for_point(QCursor.pos())
        if screen:
            geom = screen.availableGeometry()
            w = min(720, max(380, self.sizeHint().width()))
            h = max(62, self.sizeHint().height())
            self.resize(w, h)
            x = geom.left() + (geom.width() - w) // 2
            y = geom.bottom() - h - 22
            self.move(clamp_to_available_geometry(QPoint(x, y), self.size()))

    def showEvent(self, event):
        super().showEvent(event)
        if self.width() > 8 and self.height() > 8:
            self.setMask(stepped_polygon_region(self.width(), self.height(), step=2))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.width() > 8 and self.height() > 8:
            self.setMask(stepped_polygon_region(self.width(), self.height(), step=2))


class ClearAllPill(QWidget):
    """Floating stepped `'Clear all · N'` control pill shown when >= 2 cards are open."""

    clear_all_clicked = pyqtSignal()

    def __init__(self, accent_hex: str = DEFAULT_PALETTE["accent"], parent=None):
        super().__init__(parent)
        ensure_cyber_fonts_loaded()
        self._accent = accent_hex or DEFAULT_PALETTE["accent"]
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.btn = PixelButton("Clear all · 2", variant="ghost", accent_hex=self._accent, step=2, parent=self)
        self.btn.setFont(mono_font(9, bold=True))
        self.btn.setFixedHeight(30)
        self.btn.clicked.connect(self.clear_all_clicked.emit)
        layout.addWidget(self.btn)

    def update_count(self, count: int, anchor_top_right: Optional[QPoint] = None):
        self.btn.setText(f"Clear all · {count}")
        self.btn.setFixedWidth(max(132, len(self.btn.text()) * 9 + 28))
        self.adjustSize()
        if anchor_top_right is not None:
            pos = QPoint(anchor_top_right.x() - self.width(), max(10, anchor_top_right.y() - self.height() - 8))
        else:
            screen = get_screen_for_point(QCursor.pos())
            geom = screen.availableGeometry() if screen else QRect(0, 0, 1280, 800)
            pos = QPoint(geom.right() - self.width() - 36, geom.top() + 12)
        self.move(clamp_to_available_geometry(pos, self.size()))


# =============================================================================
# Permanent Click-Through Fullscreen Canvas Overlay
# =============================================================================
def _apply_win32_click_through(widget: QWidget) -> None:
    if sys.platform != "win32" or os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return
    try:
        if QGuiApplication.platformName() == "offscreen":
            return
    except Exception:
        pass
    try:
        import ctypes

        hwnd = int(widget.winId())
        if not hwnd:
            return
        GWL_EXSTYLE = -20
        WS_EX_TRANSPARENT = 0x00000020
        WS_EX_LAYERED = 0x00080000
        WS_EX_TOOLWINDOW = 0x00000080
        WS_EX_NOACTIVATE = 0x08000000
        user32 = ctypes.windll.user32
        cur = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(
            hwnd,
            GWL_EXSTYLE,
            cur | WS_EX_TRANSPARENT | WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
        )
    except Exception:
        pass


class DesktopCanvasOverlay(QWidget):
    """
    Permanent click-through fullscreen Cyber-HUD layer for:
      - Simultaneous `Alt+S` cursor ink trails & closed-loop snap pulses
      - Step-by-step walkthrough Bayer `4x4` dim cutout, focus ring, `[N]` badge,
        collision-avoided label chip, and Bezier ghost cursor
    Zero idle CPU: polling/animation timers run ONLY when tracking or animating.
    """

    loop_snapped = pyqtSignal(object, object)  # (loop_points_tuple, bbox_tuple)

    def __init__(self, accent_hex: str = DEFAULT_PALETTE["accent"], parent=None):
        super().__init__(parent)
        ensure_cyber_fonts_loaded()
        self._accent = accent_hex or DEFAULT_PALETTE["accent"]
        self._rim = DEFAULT_PALETTE["accent_deep"]

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        # Alt+S tracking state
        self._tracking_alt_s: bool = False
        self._trail_points: List[Tuple[float, float, float]] = []  # (gx, gy, monotonic_ts)
        self._last_move_ts: float = 0.0
        self._snapped_loop: Optional[LoopDetectionResult] = None
        self._snap_anim_start: float = 0.0
        self._fade_start_ts: float = 0.0
        self._fade_alpha: float = 1.0

        # Walkthrough spotlight state
        self._guide_active: bool = False
        self._guide_rect: Optional[QRect] = None  # global logical coordinates
        self._guide_mark_type: str = "ring"       # ring | bracket | arrow
        self._guide_step_num: int = 1
        self._guide_label: str = ""
        self._guide_from_pt: Optional[QPointF] = None
        self._guide_anim_start: float = 0.0

        # Timer runs ONLY while Alt+S held, trail fading, or walkthrough animating (0% idle CPU)
        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(16)  # ~60Hz
        self._tick_timer.timeout.connect(self._on_tick)

        self._sync_virtual_geometry()

    def _sync_virtual_geometry(self):
        v_geom = get_virtual_desktop_geometry()
        self.setGeometry(v_geom)

    def set_accent(self, accent_hex: str):
        self._accent = accent_hex or DEFAULT_PALETTE["accent"]
        self.update()

    # --- Alt+S Trail Mode ---
    def start_alt_s_tracking(self):
        self._sync_virtual_geometry()
        self._tracking_alt_s = True
        self._trail_points.clear()
        self._snapped_loop = None
        self._snap_anim_start = 0.0
        self._fade_start_ts = 0.0
        self._fade_alpha = 1.0

        p = QCursor.pos()
        now = time.monotonic()
        self._trail_points.append((float(p.x()), float(p.y()), now))
        self._last_move_ts = now

        if not self.isVisible():
            self.show()
        self.raise_()
        if not self._tick_timer.isActive():
            self._tick_timer.start()
        self.update()

    def finish_alt_s_tracking(self) -> Optional[LoopDetectionResult]:
        """Stop cursor polling immediately and return snapped closed loop (if formed)."""
        self._tracking_alt_s = False
        result = self._snapped_loop
        if result is None and len(self._trail_points) >= 2:
            probe = detect_closed_loop([(x, y) for x, y, _ in self._trail_points])
            if probe.is_loop:
                result = probe
                self._snapped_loop = probe

        if result is not None:
            # Brief 180ms settle flash before hiding canvas
            self._fade_start_ts = time.monotonic()
            self._fade_alpha = 1.0
        elif self._trail_points:
            # No loop -> fade trail out over 350ms
            self._fade_start_ts = time.monotonic()
            self._fade_alpha = 1.0
        else:
            self._stop_timer_if_idle()
            if not self._guide_active:
                self.hide()
        return result

    def clear_trail(self):
        self._tracking_alt_s = False
        self._trail_points.clear()
        self._snapped_loop = None
        self._fade_start_ts = 0.0
        self._stop_timer_if_idle()
        if not self._guide_active:
            self.hide()
        else:
            self.update()

    # --- Walkthrough Spotlight Mode ---
    def set_walkthrough_target(
        self,
        target_rect: Optional[QRect],
        step_num: int = 1,
        label: str = "",
        mark_type: str = "ring",
        from_point: Optional[QPoint] = None,
    ):
        self._sync_virtual_geometry()
        self._guide_active = True
        self._guide_rect = QRect(target_rect) if target_rect is not None else None
        self._guide_step_num = max(1, int(step_num))
        self._guide_label = str(label or "")[:80]
        self._guide_mark_type = (mark_type or "ring").lower()
        self._guide_from_pt = QPointF(from_point) if from_point is not None else QPointF(QCursor.pos())
        self._guide_anim_start = time.monotonic()

        if not self.isVisible():
            self.show()
        self.raise_()
        if not self._tick_timer.isActive():
            self._tick_timer.start()
        self.update()

    def clear_walkthrough(self):
        self._guide_active = False
        self._guide_rect = None
        self._guide_label = ""
        self._stop_timer_if_idle()
        if not self._tracking_alt_s and not self._trail_points and not self._snapped_loop:
            self.hide()
        else:
            self.update()

    def _stop_timer_if_idle(self):
        needs_timer = (
            self._tracking_alt_s
            or self._fade_start_ts > 0.0
            or (self._snap_anim_start > 0.0 and (time.monotonic() - self._snap_anim_start) < 0.35)
            or self._guide_active
        )
        if not needs_timer and self._tick_timer.isActive():
            self._tick_timer.stop()

    def _on_tick(self):
        now = time.monotonic()
        dirty = False

        if self._tracking_alt_s:
            cur = QCursor.pos()
            cx, cy = float(cur.x()), float(cur.y())
            if self._trail_points:
                lx, ly, lt = self._trail_points[-1]
                dist = math.hypot(cx - lx, cy - ly)
                if dist >= 2.0:
                    # Pause > 0.35s resets uncommitted stroke tail cleanly so resting pointer doesn't skew loop
                    if (now - self._last_move_ts) > 0.35 and self._snapped_loop is None:
                        self._trail_points = [(lx, ly, now)]
                    self._trail_points.append((cx, cy, now))
                    if len(self._trail_points) > 450:
                        self._trail_points = self._trail_points[-450:]
                    self._last_move_ts = now
                    dirty = True

                    if self._snapped_loop is None and len(self._trail_points) >= MIN_LOOP_POINTS_GAP + 1:
                        probe = detect_closed_loop([(px, py) for px, py, _ in self._trail_points])
                        if probe.is_loop:
                            self._snapped_loop = probe
                            self._snap_anim_start = now
                            self.loop_snapped.emit(probe.loop_points, probe.bbox)
                            dirty = True
        elif self._fade_start_ts > 0.0:
            fade_dur = 0.22 if self._snapped_loop is not None else 0.35
            elapsed = now - self._fade_start_ts
            if elapsed >= fade_dur:
                self._fade_start_ts = 0.0
                self._trail_points.clear()
                self._snapped_loop = None
                self._fade_alpha = 0.0
                dirty = True
                if not self._guide_active:
                    self._tick_timer.stop()
                    self.hide()
                    return
            else:
                self._fade_alpha = max(0.0, 1.0 - (elapsed / fade_dur))
                dirty = True

        if self._guide_active or (self._snap_anim_start > 0.0 and (now - self._snap_anim_start) < 0.35):
            dirty = True

        if dirty:
            self.update()
        self._stop_timer_if_idle()

    def showEvent(self, event):
        super().showEvent(event)
        _apply_win32_click_through(self)

    def paintEvent(self, _event):
        p = QPainter(self)
        v_origin = self.geometry().topLeft()
        now = time.monotonic()

        # 1. Walkthrough dim + Bayer cutout + focus ring + badge + chip + Bezier cursor
        if self._guide_active:
            self._paint_walkthrough_layer(p, v_origin, now)

        # 2. Alt+S trail or snapped closed loop
        if self._snapped_loop is not None or len(self._trail_points) >= 2:
            self._paint_trail_layer(p, v_origin, now)

    def _paint_trail_layer(self, p: QPainter, v_origin: QPoint, now: float):
        alpha = int(round(255 * (self._fade_alpha if self._fade_start_ts > 0.0 else 1.0)))
        if alpha <= 4:
            return
        core = QColor(self._accent)
        core.setAlpha(alpha)
        rim = QColor(self._rim)
        rim.setAlpha(min(235, alpha))

        if self._snapped_loop is not None:
            pts = self._snapped_loop.loop_points
            path = QPainterPath()
            path.moveTo(pts[0][0] - v_origin.x(), pts[0][1] - v_origin.y())
            for px, py in pts[1:]:
                path.lineTo(px - v_origin.x(), py - v_origin.y())
            path.closeSubpath()

            # Soft cyan fill tint inside snapped region
            fill = QColor(self._accent)
            fill.setAlpha(int(round(26 * (alpha / 255.0))))
            p.save()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(fill)
            p.drawPath(path)
            p.restore()

            # 320ms snap pulse halo
            core_w = 3.2
            if self._snap_anim_start > 0.0:
                pulse_t = min(1.0, (now - self._snap_anim_start) / 0.32)
                if pulse_t < 1.0:
                    expand = math.sin(pulse_t * math.pi)
                    core_w = 3.2 + 2.5 * expand
                    bx, by, bw, bh = self._snapped_loop.bbox
                    pad = 6.0 + 18.0 * pulse_t
                    pulse_col = QColor(self._accent)
                    pulse_col.setAlpha(int(round(170 * (1.0 - pulse_t))))
                    p.save()
                    p.setPen(QPen(pulse_col, 2.0))
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.drawRect(QRectF(bx - v_origin.x() - pad, by - v_origin.y() - pad, bw + 2 * pad, bh + 2 * pad))
                    p.restore()

            paint_dual_pass_path(p, path, core_color=core, rim_color=rim, core_w=core_w, rim_w=7.5)
        else:
            path = QPainterPath()
            p0 = self._trail_points[0]
            path.moveTo(p0[0] - v_origin.x(), p0[1] - v_origin.y())
            for px, py, _ in self._trail_points[1:]:
                path.lineTo(px - v_origin.x(), py - v_origin.y())
            paint_dual_pass_path(p, path, core_color=core, rim_color=rim, core_w=2.8, rim_w=6.5)

    def _paint_walkthrough_layer(self, p: QPainter, v_origin: QPoint, now: float):
        dim = QColor(3, 14, 16, 158)  # rgba(3, 14, 16, 0.62)
        if self._guide_rect is None:
            p.fillRect(self.rect(), dim)
            return

        r_local = QRect(
            self._guide_rect.x() - v_origin.x() - 8,
            self._guide_rect.y() - v_origin.y() - 8,
            self._guide_rect.width() + 16,
            self._guide_rect.height() + 16,
        )

        # Even-odd hole cutout so desktop clicks inside target are clear to see
        full_path = QPainterPath()
        full_path.addRect(QRectF(self.rect()))
        hole_path = QPainterPath()
        hole_path.addRect(QRectF(r_local))
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(dim)
        p.drawPath(full_path.subtracted(hole_path))
        p.restore()

        # 24px (6 x 4px cell) 4x4 Bayer ordered-dithered feathered border around cutout
        cell = 4
        feather_cells = 6  # 24px feather band
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        p.setPen(Qt.PenStyle.NoPen)
        feather_rect = r_local.adjusted(-feather_cells * cell, -feather_cells * cell, feather_cells * cell, feather_cells * cell)
        start_x = max(0, feather_rect.left() - (feather_rect.left() % cell))
        start_y = max(0, feather_rect.top() - (feather_rect.top() % cell))
        end_x = min(self.width(), feather_rect.right())
        end_y = min(self.height(), feather_rect.bottom())
        for yy in range(start_y, end_y, cell):
            by = (yy // cell) & 3
            for xx in range(start_x, end_x, cell):
                if r_local.contains(xx, yy):
                    continue
                dx = max(r_local.left() - xx, 0, xx - r_local.right())
                dy = max(r_local.top() - yy, 0, yy - r_local.bottom())
                d = max(dx, dy)
                if d <= 0 or d > feather_cells * cell:
                    continue
                ratio = 1.0 - (d / float(feather_cells * cell))
                bx_idx = (xx // cell) & 3
                thresh = BAYER_4X4[by][bx_idx] / 16.0
                if thresh < ratio * 0.72:
                    p.fillRect(xx, yy, cell, cell, QColor(self._accent) if thresh > ratio * 0.55 else dim)
        p.restore()

        # Hand-wobbled focus outline / bracket / arrow
        pulse = 0.5 + 0.5 * math.sin((now - self._guide_anim_start) * 4.5)
        core = QColor(self._accent)
        rim = QColor(self._rim)
        ring_path = QPainterPath()
        if self._guide_mark_type == "arrow":
            ax = r_local.center().x()
            ay = max(12, r_local.top() - 48)
            ring_path.moveTo(ax, ay)
            ring_path.lineTo(ax, r_local.top() - 4)
            ring_path.moveTo(ax - 10, r_local.top() - 14)
            ring_path.lineTo(ax, r_local.top() - 4)
            ring_path.lineTo(ax + 10, r_local.top() - 14)
        elif self._guide_mark_type == "bracket":
            L = 14
            for cx_b, cy_b, sx, sy in (
                (r_local.left(), r_local.top(), 1, 1),
                (r_local.right(), r_local.top(), -1, 1),
                (r_local.right(), r_local.bottom(), -1, -1),
                (r_local.left(), r_local.bottom(), 1, -1),
            ):
                ring_path.moveTo(cx_b, cy_b + sy * L)
                ring_path.lineTo(cx_b, cy_b)
                ring_path.lineTo(cx_b + sx * L, cy_b)
        else:
            # Hand-wobbled focus rectangle polyline
            segs = 24
            pts_w: List[QPointF] = []
            rect_f = QRectF(r_local).adjusted(-2.0 * pulse, -2.0 * pulse, 2.0 * pulse, 2.0 * pulse)
            corners = [rect_f.topLeft(), rect_f.topRight(), rect_f.bottomRight(), rect_f.bottomLeft()]
            for e in range(4):
                a = corners[e]
                b = corners[(e + 1) % 4]
                for s_i in range(segs // 4):
                    t = s_i / float(segs // 4)
                    wobble = math.sin((e * 7 + s_i) * 1.9) * 1.6
                    px = a.x() + (b.x() - a.x()) * t + (wobble if e in (1, 3) else 0.0)
                    py = a.y() + (b.y() - a.y()) * t + (wobble if e in (0, 2) else 0.0)
                    pts_w.append(QPointF(px, py))
            ring_path.moveTo(pts_w[0])
            for qp in pts_w[1:]:
                ring_path.lineTo(qp)
            ring_path.closeSubpath()

        paint_dual_pass_path(p, ring_path, core_color=core, rim_color=rim, core_w=3.0, rim_w=7.0)

        # 22x22 stepped `[N]` step badge at top-left of focus box
        badge_rect = QRect(max(4, r_local.left() - 10), max(4, r_local.top() - 10), 22, 22)
        paint_stepped_panel(
            p,
            badge_rect,
            fill_color=QColor(DEFAULT_PALETTE["accent"]),
            border_color=QColor(DEFAULT_PALETTE["bg"]),
            step=1,
            border_w=2,
        )
        p.save()
        p.setFont(mono_font(9, bold=True))
        p.setPen(QColor(DEFAULT_PALETTE["accent_ink"]))
        p.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, str(self._guide_step_num))
        p.restore()

        # 12-candidate collision-avoiding label chip (max 160px)
        if self._guide_label:
            self._paint_label_chip(p, r_local)

        # Quadratic Bezier ghost cursor glide (0.8s loop)
        if self._guide_from_pt is not None:
            start_pt = QPointF(self._guide_from_pt.x() - v_origin.x(), self._guide_from_pt.y() - v_origin.y())
            end_pt = QPointF(r_local.center())
            if math.hypot(end_pt.x() - start_pt.x(), end_pt.y() - start_pt.y()) >= 24.0:
                ctrl = QPointF((start_pt.x() + end_pt.x()) * 0.5, min(start_pt.y(), end_pt.y()) - 64.0)
                t = ((now - self._guide_anim_start) % 1.4) / 0.85
                if t <= 1.0:
                    u = 1.0 - t
                    gx = u * u * start_pt.x() + 2 * u * t * ctrl.x() + t * t * end_pt.x()
                    gy = u * u * start_pt.y() + 2 * u * t * ctrl.y() + t * t * end_pt.y()
                    self._paint_ghost_cursor(p, QPointF(gx, gy), core)

    def _paint_label_chip(self, p: QPainter, target: QRect):
        chip_w = min(160, max(78, len(self._guide_label) * 7 + 20))
        chip_h = 28
        gap = 10
        candidates = (
            QPoint(target.right() + gap, target.top()),
            QPoint(target.right() + gap, target.center().y() - chip_h // 2),
            QPoint(target.right() + gap, target.bottom() - chip_h),
            QPoint(target.left(), target.top() - chip_h - gap),
            QPoint(target.center().x() - chip_w // 2, target.top() - chip_h - gap),
            QPoint(target.right() - chip_w, target.top() - chip_h - gap),
            QPoint(target.left() - chip_w - gap, target.top()),
            QPoint(target.left() - chip_w - gap, target.center().y() - chip_h // 2),
            QPoint(target.left() - chip_w - gap, target.bottom() - chip_h),
            QPoint(target.left(), target.bottom() + gap),
            QPoint(target.center().x() - chip_w // 2, target.bottom() + gap),
            QPoint(target.right() - chip_w, target.bottom() + gap),
        )
        bounds = QRect(8, 8, max(200, self.width() - 16), max(200, self.height() - 16))
        chosen = QRect(candidates[0], QPoint(candidates[0].x() + chip_w, candidates[0].y() + chip_h))
        for c in candidates:
            cand_r = QRect(c.x(), c.y(), chip_w, chip_h)
            if bounds.contains(cand_r) and not cand_r.intersects(target):
                chosen = cand_r
                break

        paint_stepped_panel(
            p,
            chosen,
            fill_color=QColor(DEFAULT_PALETTE["panel"]),
            border_color=QColor(self._accent),
            step=2,
            border_w=2,
        )
        p.save()
        p.setFont(mono_font(8, bold=True))
        p.setPen(QColor(DEFAULT_PALETTE["ink"]))
        p.drawText(chosen.adjusted(6, 0, -6, 0), Qt.AlignmentFlag.AlignCenter, self._guide_label[:22])
        p.restore()

    @staticmethod
    def _paint_ghost_cursor(p: QPainter, pos: QPointF, core: QColor):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        x, y = int(round(pos.x())), int(round(pos.y()))
        arrow = QPainterPath()
        arrow.moveTo(x, y)
        arrow.lineTo(x + 14, y + 9)
        arrow.lineTo(x + 6, y + 10)
        arrow.lineTo(x + 9, y + 17)
        arrow.lineTo(x + 5, y + 19)
        arrow.lineTo(x + 2, y + 12)
        arrow.lineTo(x, y + 16)
        arrow.closeSubpath()
        p.setPen(QPen(QColor(DEFAULT_PALETTE["bg"]), 2))
        p.setBrush(QBrush(core))
        p.drawPath(arrow)
        p.restore()

