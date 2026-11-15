"""
OrchestraAI — Stepped Cyber-HUD Floating Overlay Manager
=========================================================
Renders non-blocking, draggable, stackable, stepped-pixel PyQt6 HUD overlays
over the desktop (`#051214` / `#071a1c` / `#78ffe2`, zero border-radius):
  - `reference_card` (specs, key-value tiles, tags)
  - `text_box` (monospace code/notes + Copy keycap)
  - `timeline` (chronological stepped timeline + LED nodes)
  - `parameter_graph` (dual-pass spline & stepped bar chart + stepped selector tiles)
  - `image_card` (4x4 Bayer ordered-dithered diagram / screenshot card)
  - `guide_checklist` (Step-Trail checklist: X of Y, ok lime check, now pulsing ring, bad coral x)
Enforces `max_overlays=4` and displays a floating `"Clear all · N"` pill whenever >= 2 cards are open.
"""

from __future__ import annotations

import base64
from collections import deque
from typing import Any, Callable, Dict, List, Optional

from PyQt6.QtCore import QObject, QPoint, QPointF, QRect, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PyQt6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..generative_ui import WIDGET_TYPES, normalize_widget_call
from .desktop_canvas_overlay import ClearAllPill
from .dpi_utils import clamp_to_available_geometry, get_screen_for_point
from .pixel_theme import (
    DEFAULT_PALETTE,
    LedIndicator,
    PixelButton,
    PixelFrame,
    SegmentedLedBar,
    bayer_dither_qimage,
    display_font,
    ensure_cyber_fonts_loaded,
    mono_font,
    paint_dual_pass_path,
    paint_stepped_panel,
    stepped_polygon_region,
)

_DEFAULT_SERIES_COLORS = ("#78ffe2", "#28c4b8", "#ffd278", "#7dffb3")


class ParameterGraphCanvas(QWidget):
    """Dual-pass Cyber-HUD spline / stepped bar chart with crisp rectangular tiles."""

    def __init__(self, data: Dict[str, Any], accent_hex: str = DEFAULT_PALETTE["accent"], parent=None):
        super().__init__(parent)
        ensure_cyber_fonts_loaded()
        self._accent = accent_hex or DEFAULT_PALETTE["accent"]
        self._unit = str(data.get("unit") or "").strip()
        self._period = str(data.get("period") or data.get("date_range") or "").strip()
        self._chart_type = str(data.get("chart_type") or "line").lower()
        self._x_labels = [str(x) for x in (data.get("x_labels") or ())]
        self._series: List[Dict[str, Any]] = []
        for idx, raw in enumerate(data.get("series") or ()):
            if not isinstance(raw, dict):
                continue
            vals = []
            for v in raw.get("values") or ():
                try:
                    vals.append(float(v))
                except Exception:
                    continue
            if vals:
                self._series.append({
                    "name": str(raw.get("name") or f"Series {idx + 1}"),
                    "values": vals,
                    "color": str(raw.get("color") or _DEFAULT_SERIES_COLORS[idx % len(_DEFAULT_SERIES_COLORS)]),
                })

        self._active_idx = 0
        if self._series:
            vals = self._series[0]["values"]
            raw_act = data.get("active_index")
            if isinstance(raw_act, int) and 0 <= raw_act < len(vals):
                self._active_idx = raw_act
            elif vals:
                self._active_idx = max(range(len(vals)), key=lambda i: vals[i])

        self._pill_rects: List[QRectF] = []
        self.setMinimumSize(320, 198)
        self.setMaximumHeight(216)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._series:
            pos = event.position()
            for idx, r in enumerate(self._pill_rects):
                if r.adjusted(-4, -4, 4, 4).contains(pos):
                    self._active_idx = idx
                    self.update()
                    event.accept()
                    return
        super().mousePressEvent(event)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        rect = self.rect().adjusted(2, 2, -2, -2)

        paint_stepped_panel(
            p,
            rect,
            fill_color=QColor(DEFAULT_PALETTE["bg"]),
            border_color=QColor(DEFAULT_PALETTE["line"]),
            step=2,
            border_w=1,
            draw_grid=True,
        )

        if not self._series:
            p.setFont(mono_font(9))
            p.setPen(QColor(DEFAULT_PALETTE["ink_3"]))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "NO TELEMETRY DATA")
            return

        primary = self._series[0]
        all_vals = [v for s in self._series for v in s["values"]]
        min_v, max_v = min(all_vals), max(all_vals)
        if min_v > 0 and (min_v / max(max_v, 1.0)) < 0.45:
            min_v = 0.0
        if min_v == max_v:
            min_v = 0.0 if min_v > 0 else min_v - 1.0
            max_v = max_v + 1.0
        span = (max_v - min_v) or 1.0
        max_len = max(len(s["values"]) for s in self._series)

        pad_l, pad_r, pad_t, pad_b = 14, 46, 18, 56
        plot = QRect(
            rect.left() + pad_l,
            rect.top() + pad_t,
            max(60, rect.width() - pad_l - pad_r),
            max(48, rect.height() - pad_t - pad_b),
        )

        p.setFont(mono_font(7))
        for frac in (0.0, 1.0 / 3.0, 2.0 / 3.0, 1.0):
            y = int(plot.bottom() - plot.height() * frac)
            p.setPen(QPen(QColor(DEFAULT_PALETTE["line"]), 1, Qt.PenStyle.DotLine))
            p.drawLine(plot.left(), y, plot.right(), y)
            val = min_v + span * frac
            rounded = round(val, 1)
            lbl = f"{int(round(rounded))}" if (abs(rounded) >= 100 or abs(rounded - round(rounded)) < 0.05) else f"{rounded:.1f}"
            p.setPen(QColor(DEFAULT_PALETTE["ink_3"]))
            p.drawText(plot.right() + 6, y - 7, 38, 14, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, lbl)

        accent_col = QColor(self._accent)
        if self._chart_type == "bar":
            slot_w = plot.width() / max(1, max_len)
            bar_w = max(6.0, min(22.0, (slot_w * 0.62) / max(1, len(self._series))))
            for s_idx, s in enumerate(self._series):
                col = QColor(s["color"])
                for i, val in enumerate(s["values"]):
                    bar_h = max(4.0, ((val - min_v) / span) * plot.height())
                    x = plot.left() + i * slot_w + (slot_w - bar_w * len(self._series)) / 2 + s_idx * bar_w
                    y = plot.bottom() - bar_h
                    is_act = (s_idx == 0 and i == self._active_idx)
                    p.setPen(QPen(QColor(DEFAULT_PALETTE["ink"] if is_act else DEFAULT_PALETTE["line_hi"]), 1))
                    p.setBrush(accent_col if is_act else col.darker(145))
                    p.drawRect(QRectF(x, y, bar_w, bar_h))
        else:
            for s_idx, s in enumerate(self._series):
                pts: List[QPointF] = []
                for i, val in enumerate(s["values"]):
                    x = plot.left() + (plot.width() / 2.0 if max_len == 1 else (i / (max_len - 1)) * plot.width())
                    y = plot.bottom() - ((val - min_v) / span) * plot.height()
                    pts.append(QPointF(x, y))

                curve_path = QPainterPath()
                curve_path.moveTo(pts[0])
                if len(pts) > 1:
                    tension = 0.22
                    for i in range(len(pts) - 1):
                        p0 = pts[i - 1] if i > 0 else pts[i]
                        p1 = pts[i]
                        p2 = pts[i + 1]
                        p3 = pts[i + 2] if i + 2 < len(pts) else pts[i + 1]
                        cp1x = p1.x() + (p2.x() - p0.x()) * tension
                        cp1y = max(float(plot.top() - 4), min(float(plot.bottom()), p1.y() + (p2.y() - p0.y()) * tension))
                        cp2x = p2.x() - (p3.x() - p1.x()) * tension
                        cp2y = max(float(plot.top() - 4), min(float(plot.bottom()), p2.y() - (p3.y() - p1.y()) * tension))
                        curve_path.cubicTo(QPointF(cp1x, cp1y), QPointF(cp2x, cp2y), p2)

                if s_idx == 0:
                    fill_col = QColor(accent_col.red(), accent_col.green(), accent_col.blue(), 34)
                    area_path = QPainterPath(curve_path)
                    area_path.lineTo(pts[-1].x(), plot.bottom())
                    area_path.lineTo(pts[0].x(), plot.bottom())
                    area_path.closeSubpath()
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(fill_col)
                    p.drawPath(area_path)

                    paint_dual_pass_path(
                        p,
                        curve_path,
                        core_color=accent_col,
                        rim_color=QColor(DEFAULT_PALETTE["accent_deep"]),
                        core_w=2.4,
                        rim_w=6.0,
                    )

                    act_i = min(self._active_idx, len(pts) - 1)
                    act_pt = pts[act_i]
                    p.setPen(QPen(QColor(DEFAULT_PALETTE["line_hot"]), 1, Qt.PenStyle.DashLine))
                    p.drawLine(int(act_pt.x()), int(act_pt.y() + 6), int(act_pt.x()), plot.bottom())
                    # Stepped square active marker instead of circular blob
                    p.fillRect(int(act_pt.x() - 5), int(act_pt.y() - 5), 10, 10, QColor(DEFAULT_PALETTE["accent_deep"]))
                    p.fillRect(int(act_pt.x() - 3), int(act_pt.y() - 3), 6, 6, QColor(DEFAULT_PALETTE["ink"]))
                else:
                    sec_col = QColor(s["color"])
                    sec_col.setAlpha(185)
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.setPen(QPen(sec_col, 1.5, Qt.PenStyle.DashLine))
                    p.drawPath(curve_path)

        # Stepped Square Selector Pills
        labels = self._x_labels if self._x_labels else [str(i + 1) for i in range(max_len)]
        pill_count = min(len(labels), 8)
        self._pill_rects = []
        if pill_count > 0:
            pill_y = plot.bottom() + 10
            pill_d = 22.0
            p.setFont(mono_font(7, bold=True))
            for i in range(pill_count):
                lbl = labels[i][:4]
                pw = pill_d if len(lbl) <= 2 else min(40.0, max(pill_d, 28.0))
                if pill_count == 1:
                    px = plot.left() + (plot.width() - pw) / 2.0
                else:
                    step_w = (plot.width() - pw) / (pill_count - 1)
                    px = plot.left() + i * step_w
                pill_rect = QRectF(px, pill_y, pw, pill_d)
                self._pill_rects.append(pill_rect)
                is_act = i == min(self._active_idx, pill_count - 1)
                paint_stepped_panel(
                    p,
                    pill_rect.toRect(),
                    fill_color=accent_col if is_act else QColor(DEFAULT_PALETTE["panel"]),
                    border_color=QColor(DEFAULT_PALETTE["accent_hi"] if is_act else DEFAULT_PALETTE["line_hi"]),
                    step=1,
                    border_w=1,
                )
                p.setPen(QColor(DEFAULT_PALETTE["accent_ink"] if is_act else DEFAULT_PALETTE["ink_2"]))
                p.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, lbl)

        footer_text = self._period
        if not footer_text and primary["values"]:
            act_i = min(self._active_idx, len(primary["values"]) - 1)
            act_lbl = labels[act_i] if act_i < len(labels) else f"#{act_i + 1}"
            unit_sfx = f" {self._unit}" if self._unit else ""
            footer_text = f"[{act_lbl}] {primary['values'][act_i]:g}{unit_sfx}"
        if footer_text:
            p.setFont(mono_font(7, bold=True))
            p.setPen(QColor(DEFAULT_PALETTE["ink_2"]))
            p.drawText(rect.left(), rect.bottom() - 16, rect.width(), 14, Qt.AlignmentFlag.AlignCenter, footer_text)


class FloatingGenerativeOverlay(QWidget):
    """Draggable, collapsible, wheel-scrollable stepped Cyber-HUD floating window."""

    closed = pyqtSignal(str)
    action_triggered = pyqtSignal(str)

    def __init__(self, widget_payload: Dict[str, Any], accent_hex: str = DEFAULT_PALETTE["accent"], parent=None):
        super().__init__(parent)
        ensure_cyber_fonts_loaded()
        self.widget_payload = widget_payload
        self.widget_id: str = widget_payload["id"]
        self.widget_type: str = widget_payload["type"]
        self._accent = accent_hex or DEFAULT_PALETTE["accent"]
        self._minimized = False
        self._drag_offset: Optional[QPoint] = None

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMinimumWidth(366)
        self.setMaximumWidth(450)
        self._build_chrome()
        self.update_widget(widget_payload)
        self.apply_theme(self._accent)

    def _build_chrome(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        self.card = PixelFrame(
            self,
            step=2,
            border_w=2,
            fill_hex=DEFAULT_PALETTE["panel"],
            border_hex=self._accent,
            draw_grid=True,
            glow_center_frac=(0.5, 0.15),
        )
        self.card.setObjectName("GenUIOverlayCard")

        card_layout = QVBoxLayout(self.card)
        card_layout.setContentsMargins(2, 2, 2, 4)
        card_layout.setSpacing(0)

        self.header = QFrame()
        self.header.setObjectName("GenUIOverlayHeader")
        self.header.setStyleSheet("background: transparent; border: none;")
        hl = QHBoxLayout(self.header)
        hl.setContentsMargins(14, 10, 12, 6)
        hl.setSpacing(8)

        self.status_led = LedIndicator("on", accent_hex=self._accent, size=8)
        hl.addWidget(self.status_led, 0, Qt.AlignmentFlag.AlignVCenter)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(1)
        self.title_lbl = QLabel()
        self.title_lbl.setFont(display_font(12, 850))
        self.title_lbl.setStyleSheet(f"color: {DEFAULT_PALETTE['ink']}; background: transparent;")
        self.subtitle_lbl = QLabel()
        self.subtitle_lbl.setFont(mono_font(8))
        self.subtitle_lbl.setStyleSheet(f"color: {DEFAULT_PALETTE['ink_3']}; background: transparent;")
        self.subtitle_lbl.hide()
        text_col.addWidget(self.title_lbl)
        text_col.addWidget(self.subtitle_lbl)

        self.expand_btn = PixelButton("↗", variant="ghost", step=1)
        self.expand_btn.setFixedSize(26, 26)
        self.expand_btn.setToolTip("Expand / Compact")
        self.expand_btn.clicked.connect(self._toggle_expand)

        self.min_btn = PixelButton("–", variant="ghost", step=1)
        self.min_btn.setFixedSize(26, 26)
        self.min_btn.setToolTip("Collapse / Expand")
        self.min_btn.clicked.connect(self._toggle_minimize)

        self.close_btn = PixelButton("✕", variant="danger", step=1)
        self.close_btn.setFixedSize(26, 26)
        self.close_btn.setToolTip("Close Overlay")
        self.close_btn.clicked.connect(self._on_close_clicked)

        hl.addLayout(text_col, 1)
        hl.addWidget(self.expand_btn)
        hl.addWidget(self.min_btn)
        hl.addWidget(self.close_btn)
        card_layout.addWidget(self.header)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setMaximumHeight(350)
        self.scroll.setStyleSheet(
            f"QScrollArea {{ background: transparent; border: none; }}"
            f"QScrollBar:vertical {{ background: {DEFAULT_PALETTE['bg']}; width: 8px; margin: 2px; border: 1px solid {DEFAULT_PALETTE['line']}; border-radius: 0px; }}"
            f"QScrollBar::handle:vertical {{ background: {DEFAULT_PALETTE['line_hi']}; border-radius: 0px; min-height: 24px; margin: 1px; }}"
            f"QScrollBar::handle:vertical:hover {{ background: {DEFAULT_PALETTE['accent']}; }}"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }"
            "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }"
        )

        self.body_host = QWidget()
        self.body_host.setStyleSheet("background: transparent;")
        self.body_layout = QVBoxLayout(self.body_host)
        self.body_layout.setContentsMargins(14, 4, 14, 12)
        self.body_layout.setSpacing(8)
        self.scroll.setWidget(self.body_host)
        card_layout.addWidget(self.scroll)
        root.addWidget(self.card)

        self.pills_container = QWidget()
        self.pills_container.setStyleSheet("background: transparent;")
        self.pills_grid = QGridLayout(self.pills_container)
        self.pills_grid.setContentsMargins(0, 0, 0, 0)
        self.pills_grid.setSpacing(6)
        self.pills_container.hide()
        root.addWidget(self.pills_container)

    def apply_theme(self, accent_hex: str):
        self._accent = accent_hex or DEFAULT_PALETTE["accent"]
        self.card.set_colors(fill_hex=DEFAULT_PALETTE["panel"], border_hex=self._accent)
        self.status_led.set_state("on", accent_hex=self._accent)
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        if self.width() > 10 and self.height() > 10:
            self.setMask(stepped_polygon_region(self.width(), self.height(), step=2))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.width() > 10 and self.height() > 10:
            self.setMask(stepped_polygon_region(self.width(), self.height(), step=2))

    def _clear_body(self):
        while self.body_layout.count():
            item = self.body_layout.takeAt(0)
            if w := item.widget():
                w.deleteLater()
        while self.pills_grid.count():
            item = self.pills_grid.takeAt(0)
            if w := item.widget():
                w.deleteLater()
        self.pills_container.hide()

    def update_widget(self, payload: Dict[str, Any]):
        self.widget_payload = payload
        self.widget_type = payload["type"]
        data = payload.get("data") or {}
        self.title_lbl.setText(str(payload.get("title") or "Widget"))
        sub = str(data.get("subtitle") or "").strip()
        if sub:
            self.subtitle_lbl.setText(sub)
            self.subtitle_lbl.show()
        else:
            self.subtitle_lbl.hide()

        self._clear_body()
        builders: Dict[str, Callable[[Dict[str, Any]], None]] = {
            "reference_card": self._populate_reference_card,
            "text_box": self._populate_text_box,
            "timeline": self._populate_timeline,
            "parameter_graph": self._populate_parameter_graph,
            "image_card": self._populate_image_card,
            "guide_checklist": self._populate_guide_checklist,
        }
        builder = builders.get(self.widget_type, self._populate_text_box)
        builder(data)
        self._populate_stepped_tiles(data)
        self.body_host.adjustSize()
        body_h = self.body_host.sizeHint().height()
        self.scroll.setMinimumHeight(min(340, max(64, body_h + 2)))
        self.adjustSize()

    def _populate_stepped_tiles(self, data: Dict[str, Any]):
        metrics = data.get("metrics") or []
        actions = data.get("actions") or []
        items: List[tuple] = []
        for idx, m in enumerate(metrics):
            if isinstance(m, dict):
                items.append(("metric", idx, m))
        for idx, a in enumerate(actions):
            if isinstance(a, dict):
                items.append(("action", idx, a))
        if not items:
            self.pills_container.hide()
            return

        tone_borders = {
            "coral": DEFAULT_PALETTE["danger"],
            "amber": DEFAULT_PALETTE["amber"],
            "emerald": DEFAULT_PALETTE["lime"],
            "neutral": DEFAULT_PALETTE["line_hi"],
        }

        for pos, (kind, _idx, obj) in enumerate(items):
            row = pos // 2
            col = pos % 2
            col_span = 2 if (pos == len(items) - 1 and len(items) % 2 == 1) else 1

            if kind == "metric":
                tone = str(obj.get("tone") or "neutral").lower()
                b_hex = tone_borders.get(tone, self._accent)
                tile = PixelFrame(self, step=2, border_w=2, fill_hex=DEFAULT_PALETTE["panel"], border_hex=b_hex)
                tile.setMinimumHeight(62)
                pl = QVBoxLayout(tile)
                pl.setContentsMargins(12, 8, 12, 8)
                pl.setSpacing(2)
                lbl = QLabel(str(obj.get("label") or "").upper())
                lbl.setFont(mono_font(7, bold=True))
                lbl.setStyleSheet(f"color: {DEFAULT_PALETTE['ink_3']}; background: transparent;")
                bot = QHBoxLayout()
                bot.setSpacing(6)
                val_lbl = QLabel(str(obj.get("value") or ""))
                val_lbl.setFont(display_font(15, 850))
                val_lbl.setStyleSheet(f"color: {DEFAULT_PALETTE['ink']}; background: transparent;")
                bot.addWidget(val_lbl)
                if delta := (obj.get("delta") or obj.get("trend")):
                    d_lbl = QLabel(str(delta))
                    d_lbl.setFont(mono_font(8, bold=True))
                    d_lbl.setStyleSheet(f"color: {b_hex}; background: {DEFAULT_PALETTE['bg']}; padding: 1px 6px; border: 1px solid {b_hex}; border-radius: 0px;")
                    bot.addWidget(d_lbl)
                bot.addStretch()
                pl.addWidget(lbl)
                pl.addLayout(bot)
                self.pills_grid.addWidget(tile, row, col, 1, col_span)
            else:
                btn = PixelButton(f"{obj.get('label') or 'Action'}", variant="ghost", accent_hex=self._accent, step=2)
                btn.setMinimumHeight(40)
                prompt = str(obj.get("prompt") or obj.get("label") or "")
                btn.clicked.connect(lambda _=False, p=prompt: self.action_triggered.emit(p))
                self.pills_grid.addWidget(btn, row, col, 1, col_span)

        self.pills_container.show()

    def _add_muted_label(self, text: str, wrap: bool = True):
        lbl = QLabel(text)
        lbl.setFont(mono_font(8))
        lbl.setWordWrap(wrap)
        lbl.setStyleSheet(f"color: {DEFAULT_PALETTE['ink_3']}; background: transparent;")
        self.body_layout.addWidget(lbl)

    def _populate_reference_card(self, data: Dict[str, Any]):
        if summary := data.get("summary"):
            lbl = QLabel(str(summary))
            lbl.setFont(mono_font(9))
            lbl.setWordWrap(True)
            lbl.setStyleSheet(f"color: {DEFAULT_PALETTE['ink']}; background: transparent;")
            self.body_layout.addWidget(lbl)

        fields = data.get("fields") or []
        if isinstance(fields, list) and fields:
            grid_wrap = QWidget()
            grid_wrap.setStyleSheet("background: transparent;")
            grid = QGridLayout(grid_wrap)
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setSpacing(6)
            for idx, fld in enumerate(fields):
                if not isinstance(fld, dict):
                    continue
                tile = PixelFrame(self, step=2, border_w=2, fill_hex=DEFAULT_PALETTE["bg"], border_hex=DEFAULT_PALETTE["line_hi"])
                tl = QVBoxLayout(tile)
                tl.setContentsMargins(10, 6, 10, 6)
                tl.setSpacing(2)
                k_lbl = QLabel(str(fld.get("label") or fld.get("key") or "").upper())
                k_lbl.setFont(mono_font(7, bold=True))
                k_lbl.setStyleSheet(f"color: {DEFAULT_PALETTE['ink_3']}; background: transparent;")
                v_lbl = QLabel(str(fld.get("value") or ""))
                v_lbl.setFont(mono_font(10, bold=True))
                v_lbl.setWordWrap(True)
                v_lbl.setStyleSheet(f"color: {DEFAULT_PALETTE['ink']}; background: transparent;")
                tl.addWidget(k_lbl)
                tl.addWidget(v_lbl)
                grid.addWidget(tile, idx // 2, idx % 2)
            self.body_layout.addWidget(grid_wrap)

        if tags := data.get("tags"):
            tag_lbl = QLabel("  ·  ".join(str(t) for t in tags))
            tag_lbl.setFont(mono_font(8))
            tag_lbl.setWordWrap(True)
            tag_lbl.setStyleSheet(f"color: {self._accent}; background: transparent;")
            self.body_layout.addWidget(tag_lbl)

    def _populate_text_box(self, data: Dict[str, Any]):
        body = str(data.get("body") or data.get("text") or data.get("content") or "")
        box = PixelFrame(self, step=2, border_w=2, fill_hex=DEFAULT_PALETTE["bg"], border_hex=DEFAULT_PALETTE["line_hi"])
        bl = QVBoxLayout(box)
        bl.setContentsMargins(10, 8, 10, 8)
        txt = QLabel(body)
        txt.setWordWrap(True)
        txt.setFont(mono_font(9))
        txt.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        txt.setStyleSheet(f"color: {DEFAULT_PALETTE['ink']}; background: transparent;")
        bl.addWidget(txt)
        self.body_layout.addWidget(box)

        footer = QHBoxLayout()
        words = len(body.split()) if body.strip() else 0
        count_lbl = QLabel(f"{words} WORDS")
        count_lbl.setFont(mono_font(7, bold=True))
        count_lbl.setStyleSheet(f"color: {DEFAULT_PALETTE['ink_3']}; background: transparent;")
        copy_btn = PixelButton("Copy Text", variant="ghost", step=1)
        copy_btn.setFixedSize(88, 24)
        copy_btn.clicked.connect(lambda: QApplication.clipboard().setText(body) if QApplication.clipboard() else None)
        footer.addWidget(count_lbl)
        footer.addStretch()
        footer.addWidget(copy_btn)
        self.body_layout.addLayout(footer)

    def _populate_timeline(self, data: Dict[str, Any]):
        if summary := data.get("summary"):
            self._add_muted_label(str(summary))
        events = data.get("events") or data.get("steps") or []
        if not events:
            self._add_muted_label("No timeline events provided.")
            return
        for ev in events:
            if not isinstance(ev, dict):
                continue
            status = str(ev.get("status") or "pending").lower()
            led_state = "on" if status == "done" else ("busy" if status == "active" else "off")
            led_col = DEFAULT_PALETTE["lime"] if status == "done" else self._accent
            row_frame = PixelFrame(
                self,
                step=2,
                border_w=2,
                fill_hex=DEFAULT_PALETTE["bg"],
                border_hex=self._accent if status == "active" else DEFAULT_PALETTE["line_hi"],
            )
            rl = QHBoxLayout(row_frame)
            rl.setContentsMargins(10, 8, 10, 8)
            rl.setSpacing(8)
            dot = LedIndicator(led_state, accent_hex=led_col, size=8)
            col = QVBoxLayout()
            col.setSpacing(2)
            if t_str := (ev.get("time") or ev.get("date") or ev.get("step")):
                t_lbl = QLabel(str(t_str).upper())
                t_lbl.setFont(mono_font(7, bold=True))
                t_lbl.setStyleSheet(f"color: {self._accent}; background: transparent;")
                col.addWidget(t_lbl)
            title_lbl = QLabel(str(ev.get("title") or ev.get("label") or "Step"))
            title_lbl.setFont(mono_font(9, bold=True))
            title_lbl.setWordWrap(True)
            title_lbl.setStyleSheet(f"color: {DEFAULT_PALETTE['ink']}; background: transparent;")
            col.addWidget(title_lbl)
            if desc := (ev.get("description") or ev.get("detail")):
                d_lbl = QLabel(str(desc))
                d_lbl.setFont(mono_font(8))
                d_lbl.setWordWrap(True)
                d_lbl.setStyleSheet(f"color: {DEFAULT_PALETTE['ink_2']}; background: transparent;")
                col.addWidget(d_lbl)
            rl.addWidget(dot, 0, Qt.AlignmentFlag.AlignTop)
            rl.addLayout(col, 1)
            self.body_layout.addWidget(row_frame)

    def _populate_parameter_graph(self, data: Dict[str, Any]):
        canvas = ParameterGraphCanvas(data, accent_hex=self._accent, parent=self.body_host)
        self.body_layout.addWidget(canvas)

        series_list = data.get("series") or ()
        if len(series_list) > 1:
            legend_items = [
                f"[{s.get('name', f'Series {i + 1}')}]"
                for i, s in enumerate(series_list)
                if isinstance(s, dict)
            ]
            if legend_items:
                leg = QLabel("  ".join(legend_items))
                leg.setFont(mono_font(8))
                leg.setWordWrap(True)
                leg.setAlignment(Qt.AlignmentFlag.AlignCenter)
                leg.setStyleSheet(f"color: {DEFAULT_PALETTE['ink_2']}; background: transparent;")
                self.body_layout.addWidget(leg)

    def _populate_image_card(self, data: Dict[str, Any]):
        """Render Bayer 4x4 ordered-dithered diagram/screenshot inside a stepped frame."""
        b64 = str(data.get("image_base64") or "").strip()
        src_img = QImage()
        if b64:
            try:
                raw_b64 = b64.split(",", 1)[1] if "," in b64 and b64.lower().startswith("data:") else b64
                src_img.loadFromData(base64.b64decode(raw_b64))
            except Exception:
                src_img = QImage()

        if src_img.isNull():
            # Fallback vector gradient diagram if image payload is absent/URL-only
            src_img = QImage(320, 160, QImage.Format.Format_RGBA8888)
            src_img.fill(QColor(DEFAULT_PALETTE["bg"]))
            qp = QPainter(src_img)
            qp.setPen(QPen(QColor(self._accent), 2))
            qp.drawRect(18, 18, 284, 124)
            qp.drawLine(18, 110, 96, 62)
            qp.drawLine(96, 62, 184, 92)
            qp.drawLine(184, 92, 302, 34)
            qp.end()

        dither_enabled = data.get("dither", True) is not False
        shown = bayer_dither_qimage(src_img, target_w=328, fg_hex=self._accent, pixel_size=2) if dither_enabled else src_img

        frame = PixelFrame(self, step=2, border_w=2, fill_hex=DEFAULT_PALETTE["bg"], border_hex=DEFAULT_PALETTE["line_hi"])
        fl = QVBoxLayout(frame)
        fl.setContentsMargins(6, 6, 6, 6)
        img_lbl = QLabel()
        img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pix = QPixmap.fromImage(shown).scaled(328, 200, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)
        img_lbl.setPixmap(pix)
        fl.addWidget(img_lbl)
        self.body_layout.addWidget(frame)

        if caption := data.get("caption"):
            self._add_muted_label(str(caption))

    def _populate_guide_checklist(self, data: Dict[str, Any]):
        """Render Step-Trail Checklist Card (`X of Y`, now ring, ok lime check, bad coral x)."""
        steps = [s for s in (data.get("steps") or ()) if isinstance(s, dict)]
        total = max(1, len(steps))
        done_count = sum(1 for s in steps if str(s.get("status") or "todo").lower() == "ok")
        cur_idx = next(
            (idx for idx, s in enumerate(steps) if str(s.get("status") or "todo").lower() == "now"),
            done_count,
        )

        prog_row = QHBoxLayout()
        prog_lbl = QLabel(f"{done_count} OF {len(steps)} COMPLETE")
        prog_lbl.setFont(mono_font(8, bold=True))
        prog_lbl.setStyleSheet(f"color: {self._accent}; background: transparent;")
        seg_bar = SegmentedLedBar(total=total, current=min(cur_idx, total), seg_w=14, seg_h=6, accent_hex=self._accent)
        prog_row.addWidget(prog_lbl)
        prog_row.addStretch()
        prog_row.addWidget(seg_bar)
        self.body_layout.addLayout(prog_row)

        for idx, step in enumerate(steps):
            st = str(step.get("status") or "todo").lower()
            label = str(step.get("label") or f"Step {idx + 1}")
            reason = str(step.get("reason") or "").strip()

            b_col = DEFAULT_PALETTE["line"]
            if st == "now":
                b_col = self._accent
            elif st == "ok":
                b_col = DEFAULT_PALETTE["lime"]
            elif st == "bad":
                b_col = DEFAULT_PALETTE["danger"]

            row_frame = PixelFrame(self, step=2, border_w=2 if st == "now" else 1, fill_hex=DEFAULT_PALETTE["bg"], border_hex=b_col)
            rl = QHBoxLayout(row_frame)
            rl.setContentsMargins(10, 7, 10, 7)
            rl.setSpacing(8)

            if st == "now":
                icon_w: QWidget = LedIndicator("busy", accent_hex=self._accent, size=8)
            else:
                glyph = "✓" if st == "ok" else ("✕" if st == "bad" else "□")
                g_col = DEFAULT_PALETTE["lime"] if st == "ok" else (DEFAULT_PALETTE["danger"] if st == "bad" else DEFAULT_PALETTE["ink_3"])
                g_lbl = QLabel(glyph)
                g_lbl.setFixedWidth(16)
                g_lbl.setFont(mono_font(9, bold=True))
                g_lbl.setStyleSheet(f"color: {g_col}; background: transparent;")
                icon_w = g_lbl

            col = QVBoxLayout()
            col.setSpacing(1)
            txt = QLabel(label)
            f = mono_font(9, bold=(st == "now"))
            if st == "ok":
                f.setStrikeOut(True)
            txt.setFont(f)
            txt.setWordWrap(True)
            t_col = DEFAULT_PALETTE["ink"] if st == "now" else (DEFAULT_PALETTE["ink_3"] if st == "ok" else DEFAULT_PALETTE["ink_2"])
            txt.setStyleSheet(f"color: {t_col}; background: transparent;")
            col.addWidget(txt)

            if st == "bad" and reason:
                r_lbl = QLabel(reason)
                r_lbl.setFont(mono_font(8))
                r_lbl.setWordWrap(True)
                r_lbl.setStyleSheet(f"color: {DEFAULT_PALETTE['danger']}; background: transparent;")
                col.addWidget(r_lbl)

            rl.addWidget(icon_w, 0, Qt.AlignmentFlag.AlignTop)
            rl.addLayout(col, 1)
            self.body_layout.addWidget(row_frame)

    def _toggle_expand(self):
        if self._minimized:
            self._toggle_minimize()
        is_wide = self.maximumWidth() > 470
        self.setMinimumWidth(366 if is_wide else 470)
        self.setMaximumWidth(450 if is_wide else 560)
        self.adjustSize()

    def _toggle_minimize(self):
        self._minimized = not self._minimized
        self.scroll.setVisible(not self._minimized)
        if not self._minimized and self.pills_grid.count() > 0:
            self.pills_container.show()
        else:
            self.pills_container.hide()
        self.min_btn.setText("+" if self._minimized else "–")
        self.adjustSize()

    def _on_close_clicked(self):
        self.closed.emit(self.widget_id)
        self.close()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() <= 54:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self.raise_()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            target = event.globalPosition().toPoint() - self._drag_offset
            self.move(clamp_to_available_geometry(target, self.size()))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_offset = None
        super().mouseReleaseEvent(event)


class FloatingOverlayManager(QObject):
    """Windowing coordinator for non-blocking desktop Cyber-HUD overlays (max 4 open + Clear-all pill)."""

    action_triggered = pyqtSignal(str)

    def __init__(self, parent=None, max_overlays: int = 4):
        super().__init__(parent)
        self._overlays: Dict[str, FloatingGenerativeOverlay] = {}
        self._order: deque[str] = deque()
        self._max_overlays = max(1, int(max_overlays))
        self._accent = DEFAULT_PALETTE["accent"]
        self._cascade_idx = 0
        self._clear_pill: Optional[ClearAllPill] = None

    def _ensure_clear_pill(self) -> ClearAllPill:
        if self._clear_pill is None:
            self._clear_pill = ClearAllPill(accent_hex=self._accent)
            self._clear_pill.clear_all_clicked.connect(self.close_all)
        return self._clear_pill

    def _sync_clear_pill(self):
        count = len(self._overlays)
        if count >= 2:
            pill = self._ensure_clear_pill()
            anchor = None
            if self._order and (first := self._overlays.get(self._order[0])):
                anchor = first.frameGeometry().topRight()
            pill.update_count(count, anchor_top_right=anchor)
            pill.show()
            pill.raise_()
        elif self._clear_pill is not None:
            self._clear_pill.hide()

    def spawn_widget(
        self,
        raw_widget: Any,
        anchor_pos: Optional[QPoint] = None,
    ) -> Optional[FloatingGenerativeOverlay]:
        widget = normalize_widget_call(raw_widget)
        if not widget or widget["type"] not in WIDGET_TYPES:
            return None

        w_id = widget["id"]
        if existing := self._overlays.get(w_id):
            existing.update_widget(widget)
            existing.show()
            existing.raise_()
            self._sync_clear_pill()
            return existing

        while len(self._order) >= self._max_overlays:
            oldest_id = self._order.popleft()
            self.close_widget(oldest_id)

        overlay = FloatingGenerativeOverlay(widget, accent_hex=self._accent)
        overlay.closed.connect(self._on_overlay_closed)
        overlay.action_triggered.connect(self.action_triggered.emit)

        ref_pt = anchor_pos or (self.parent().geometry().center() if isinstance(self.parent(), QWidget) else QPoint(200, 200))
        screen = get_screen_for_point(ref_pt)
        geom = screen.availableGeometry() if screen else QRect(0, 0, 1280, 800)
        offset = (self._cascade_idx % 4) * 28
        self._cascade_idx += 1
        target = QPoint(geom.right() - overlay.width() - 36 - offset, geom.top() + 52 + offset)
        overlay.move(clamp_to_available_geometry(target, overlay.size()))
        overlay.show()
        overlay.raise_()

        self._overlays[w_id] = overlay
        self._order.append(w_id)
        self._sync_clear_pill()
        return overlay

    def _on_overlay_closed(self, widget_id: str):
        self._overlays.pop(widget_id, None)
        if widget_id in self._order:
            self._order.remove(widget_id)
        self._sync_clear_pill()

    def close_widget(self, widget_id: str):
        if overlay := self._overlays.pop(widget_id, None):
            overlay.close()
        if widget_id in self._order:
            self._order.remove(widget_id)
        self._sync_clear_pill()

    def close_all(self):
        for w_id in list(self._overlays.keys()):
            self.close_widget(w_id)
        if self._clear_pill is not None:
            self._clear_pill.hide()

    def apply_character_theme(self, profile: Dict[str, Any]):
        accent = ((profile or {}).get("theme") or {}).get("accent") or DEFAULT_PALETTE["accent"]
        self._accent = accent
        for overlay in self._overlays.values():
            overlay.apply_theme(accent)
