"""
Unit tests for orchestra.ui.spatial_theme
==========================================
Verifies spatial theme palettes, fonts, and glass painting.
"""

import sys
from unittest.mock import MagicMock
import pytest
from PyQt6.QtWidgets import QApplication
from PyQt6.QtGui import QPainter, QPixmap

from orchestra.ui.spatial_theme import (
    SPATIAL_PALETTE,
    spatial_font,
    paint_spatial_glass_panel,
    SpatialGlassFrame,
    SpatialCapsuleButton,
)


_QAPP = None

def _ensure_app():
    global _QAPP
    app = QApplication.instance()
    if not app:
        _QAPP = QApplication([])
        app = _QAPP
    return app


def test_spatial_palette_tokens():
    """Verify visionOS/monolith palette tokens exist."""
    assert "bg" in SPATIAL_PALETTE
    assert SPATIAL_PALETTE["bg"] == "#07080A"
    assert SPATIAL_PALETTE["accent"] == "#FF5B00"
    assert "border_specular" in SPATIAL_PALETTE


def test_spatial_font():
    """Verify spatial font generation."""
    font = spatial_font(13)
    assert font.pointSize() == 13


def test_paint_spatial_glass_panel():
    """Verify glass panel paints onto pixmap without crashes."""
    _ensure_app()
    pix = QPixmap(200, 100)
    painter = QPainter(pix)
    paint_spatial_glass_panel(painter, pix.rect(), radius=18.0)
    painter.end()
    assert not pix.isNull()


def test_spatial_widgets_lifecycle():
    """Verify SpatialGlassFrame and SpatialCapsuleButton instantiations."""
    _ensure_app()
    frame = SpatialGlassFrame(radius=20.0)
    assert frame.radius == 20.0

    btn = SpatialCapsuleButton("Click Me")
    assert btn.text() == "Click Me"


def test_spatial_theme_components():
    """Verify SpatialButton, SpatialIndicator, SpatialKeycapBadge lifecycle."""
    _ensure_app()
    from orchestra.ui.spatial_theme import (
        SpatialButton,
        SpatialIndicator,
        SpatialKeycapBadge,
        resolve_spatial_palette,
    )

    pal = resolve_spatial_palette({"theme": {"accent": "#00F2FE"}})
    assert pal["accent"] == "#00F2FE"
    assert pal["bg"] == "#07080A"

    s_btn = SpatialButton("Test", variant="primary", accent_hex="#00F2FE")
    assert s_btn.text() == "Test"
    s_btn.set_variant("danger")
    assert s_btn._variant == "danger"

    indicator = SpatialIndicator("on", accent_hex="#00F2FE")
    indicator.set_state("busy", accent_hex="#FF5A5F")
    assert indicator._state == "busy"

    badge = SpatialKeycapBadge("ALT+S")
    badge.set_down(True)
    assert badge._down is True


def test_spatial_chat_popup_lifecycle():
    """Verify ChatBubblePopup lifecycle, methods, and persona theme application."""
    _ensure_app()
    from orchestra.ui.chat_popup import ChatBubblePopup

    popup = ChatBubblePopup()
    try:
        assert popup.width() >= 340
        popup.apply_character_theme({
            "id": "jarvis",
            "name": "J.A.R.V.I.S.",
            "role_badge": "Executive AI",
            "avatar_emoji": "🔷",
            "theme": {"accent": "#00F2FE"},
        })
        assert popup.title_label.text() == "J.A.R.V.I.S."

        popup.set_response("Hello from spatial core.", options=[{"label": "Status", "value": "status"}])
        assert len(popup.chat_history) == 1
        assert popup.chat_history[0]["text"] == "Hello from spatial core."

        popup.set_loading(True)
        assert popup._loading_active is True
        popup.set_loading(False)
        assert popup._loading_active is False

        popup.set_voice_listening_ui(True, is_ptt=True)
        assert popup._ptt_active is True
        popup.set_voice_listening_ui(False)
        assert popup._ptt_active is False

        popup.clear_history_display()
        assert len(popup.chat_history) == 0

        # Verify Quick Tasks Bar (Ref: Images 2, 3, 4)
        assert hasattr(popup, "quick_tasks_bar")
        assert len(popup._quick_task_buttons) == 4
        assert "Timer" in popup._quick_task_buttons[0].text()
    finally:
        popup.close()


def test_spatial_circular_glass_lens():
    """Verify 3D circular glass lens painting and widget lifecycle (Ref: Image 4)."""
    _ensure_app()
    from orchestra.ui.spatial_theme import paint_circular_glass_lens, SpatialCircularGlassLens

    pix = QPixmap(160, 160)
    painter = QPainter(pix)
    paint_circular_glass_lens(painter, pix.rect(), pulse=0.5)
    painter.end()
    assert not pix.isNull()

    lens_widget = SpatialCircularGlassLens(size=140, accent_hex="#00F2FE")
    assert lens_widget.width() == 140
    assert lens_widget.height() == 140
    lens_widget.set_pulse(0.8)
    assert lens_widget._pulse == 0.8


def test_communicator_frame_and_spatial_primitives():
    """Verify SpatialCommunicatorFrame, badges, waveform pill, and send pill."""
    _ensure_app()
    from orchestra.ui.spatial_theme import (
        SpatialCommunicatorFrame,
        SpatialCameraSensorBadge,
        SpatialWaveformPill,
        SpatialSendPill,
        SpatialMiniToggle,
        SpatialBotAvatarBadge,
        build_communicator_path,
    )
    from PyQt6.QtCore import QRectF, Qt

    # 1. Bezier path generation
    rect = QRectF(0, 0, 480, 750)
    path = build_communicator_path(rect, r=26.0, nd=14.0, wd=14.0)
    assert not path.isEmpty()

    # 2. Communicator frame widget
    frame = SpatialCommunicatorFrame()
    assert frame.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    frame.set_colors(fill_hex="#080A0F", border_hex="#00F2FE")

    # 3. Badges and Controls
    badge = SpatialCameraSensorBadge()
    assert badge.width() == 36
    assert badge.height() == 18

    avatar = SpatialBotAvatarBadge(size=22)
    assert avatar.width() == 22
    assert avatar.height() == 22

    wave = SpatialWaveformPill()
    assert wave.width() == 48
    wave.set_audio_level(0.75)
    assert wave._rms_level == 0.75

    send_btn = SpatialSendPill("SEND")
    assert send_btn.text() == "SEND"

    toggle = SpatialMiniToggle(checked=True)
    assert toggle._checked is True


def test_communicator_chat_popup_elements():
    """Verify ChatBubblePopup uses the new communicator card and capsule dock layout."""
    _ensure_app()
    from orchestra.ui.chat_popup import ChatBubblePopup
    from orchestra.ui.spatial_theme import SpatialCommunicatorFrame, SpatialWaveformPill, SpatialSendPill

    popup = ChatBubblePopup()
    try:
        assert isinstance(popup.card, SpatialCommunicatorFrame)
        assert hasattr(popup, "sensor_badge")
        assert hasattr(popup, "waveform_pill")
        assert isinstance(popup.waveform_pill, SpatialWaveformPill)
        assert hasattr(popup, "send_btn")
        assert isinstance(popup.send_btn, SpatialSendPill)
        assert hasattr(popup, "mini_toggle")

        # Set responses to test bot and user bubble generation
        popup.set_response("Darki online. Standing by.")
        assert len(popup.chat_history) == 1
        assert popup.chat_history[0]["sender"] == "bot"

        # Verify scroll area is active when chats are present
        assert not popup.scroll_area.isHidden()
    finally:
        popup.close()
