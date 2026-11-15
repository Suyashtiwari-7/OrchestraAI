"""
OrchestraAI — Cyber-HUD Design System, Sound Cues, Circle-to-Ask,
Setup Wizard, Settings Command Panel, GuideRunner & Vision Locate Tests.
All UI tests run headless with QT_QPA_PLATFORM=offscreen and zero network/disk leakage.
"""

from __future__ import annotations

import base64
import io
import json
import math
import os
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, QPointF, Qt
from PyQt6.QtGui import QColor, QImage, QMouseEvent
from PyQt6.QtWidgets import QApplication, QLabel


_QAPP = None


def _ensure_qapp():
    global _QAPP
    app = QApplication.instance()
    if app is None:
        _QAPP = QApplication([])
        app = _QAPP
    return app


def _tiny_png_b64(width: int = 64, height: int = 48) -> str:
    from PIL import Image

    im = Image.new("RGB", (width, height), (12, 42, 44))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


# ---------------------------------------------------------------------------
# 1. Pixel Theme, Stepped Geometry, Palette, Bayer Dithering & Tactile Controls
# ---------------------------------------------------------------------------
def test_pixel_theme_geometry_palette_dithering_and_controls():
    _ensure_qapp()
    from orchestra.ui.pixel_theme import (
        DEFAULT_PALETTE,
        InlineConfirmButton,
        KeycapBadge,
        LedIndicator,
        PixelButton,
        PixelFrame,
        PixelSwitch,
        SegmentedLedBar,
        bayer_dither_qimage,
        ensure_cyber_fonts_loaded,
        resolve_theme_palette,
        stepped_polygon_points,
        stepped_polygon_region,
    )

    disp_fam, mono_fam = ensure_cyber_fonts_loaded()
    assert disp_fam and mono_fam

    pts = stepped_polygon_points(0, 0, 120, 40, step=2)
    assert len(pts) == 20
    region = stepped_polygon_region(120, 40, step=2)
    assert not region.isEmpty()

    # Cyber Mint default regardless of persona accent unless character_tint_enabled=True
    persona = {"theme": {"accent": "#ff66aa"}}
    assert resolve_theme_palette(persona, use_character_tint=False)["accent"].lower() == "#78ffe2"
    assert resolve_theme_palette(persona, use_character_tint=True)["accent"].lower() == "#ff66aa"

    # Bayer 4x4 ordered dither produces exact 4-tone palette colors
    src = QImage(24, 24, QImage.Format.Format_RGBA8888)
    for y in range(24):
        for x in range(24):
            val = int((x + y) * 255 / 46)
            src.setPixelColor(x, y, QColor(val, val, val, 255))
    dith = bayer_dither_qimage(src, target_w=24, pixel_size=2)
    assert not dith.isNull()
    allowed = {
        QColor(DEFAULT_PALETTE["bg"]).rgb(),
        QColor(DEFAULT_PALETTE["accent_deep"]).rgb(),
        QColor(DEFAULT_PALETTE["accent_mid"]).rgb(),
        QColor(DEFAULT_PALETTE["accent"]).rgb(),
    }
    found_rgb = {dith.pixel(x, y) for y in range(dith.height()) for x in range(dith.width())}
    assert found_rgb.issubset(allowed)
    assert len(found_rgb) >= 2

    # Offscreen render of all custom tactile controls
    frame = PixelFrame(draw_grid=True, glow_center_frac=(0.5, 0.5))
    frame.resize(120, 60)
    assert not frame.grab().isNull()

    btn = PixelButton("Execute", variant="primary")
    btn.resize(110, 30)
    assert not btn.grab().isNull()

    led = LedIndicator("busy")
    assert not led.grab().isNull()
    led.set_state("on")
    assert not led.grab().isNull()

    bar = SegmentedLedBar(total=4, current=2)
    assert not bar.grab().isNull()

    sw = PixelSwitch(checked=False)
    assert sw.isChecked() is False
    sw.click()
    assert sw.isChecked() is True
    assert not sw.grab().isNull()

    key = KeycapBadge("ALT")
    key.set_down(True)
    assert not key.grab().isNull()

    confirm_btn = InlineConfirmButton("Delete", "Confirm", min_w=84)
    fired = []
    confirm_btn.confirmed.connect(lambda: fired.append(True))
    confirm_btn.click()
    assert confirm_btn._armed is True
    assert confirm_btn.text() == "Confirm"
    assert fired == []
    confirm_btn.click()
    assert fired == [True]
    assert confirm_btn._armed is False
    assert confirm_btn.text() == "Delete"
    confirm_btn.disarm()


# ---------------------------------------------------------------------------
# 2. STTEngine-Safe Sound Cues & Cooldown
# ---------------------------------------------------------------------------
def test_sound_cues_wav_and_cooldown(tmp_path):
    _ensure_qapp()
    from orchestra.config import settings
    from orchestra.voice.sound_cues import SoundCuePlayer, generate_cue_buffers

    buffers = generate_cue_buffers()
    expected = {"open", "close", "click", "listen_start", "snap", "step", "done", "error"}
    assert set(buffers.keys()) == expected
    for name, arr in buffers.items():
        assert len(arr) > 100
        assert arr.dtype == np.float32

    orig_sfx = getattr(settings, "ui_sound_effects_enabled", True)
    try:
        settings.ui_sound_effects_enabled = True
        player = SoundCuePlayer(cache_dir=tmp_path)
        player.ensure_ready()
        assert (tmp_path / "cue_snap.wav").is_file()
        assert (tmp_path / "cue_listen_start.wav").is_file()

        assert player.should_play("snap", now=10.00) is True
        assert player.should_play("snap", now=10.04) is False  # < 85ms cooldown
        assert player.should_play("snap", now=10.10) is True   # >= 85ms cooldown

        settings.ui_sound_effects_enabled = False
        assert player.should_play("snap", now=20.00) is False
    finally:
        settings.ui_sound_effects_enabled = orig_sfx


# ---------------------------------------------------------------------------
# 3. Circle-to-Ask Closed-Loop Math, Composite Glow & Sibling Controls
# ---------------------------------------------------------------------------
def test_desktop_canvas_closed_loop_and_composite():
    _ensure_qapp()
    from PIL import Image
    from orchestra.ui.desktop_canvas_overlay import (
        ClearAllPill,
        DesktopCanvasOverlay,
        GuideCaptionPill,
        composite_loop_on_image,
        detect_closed_loop,
    )

    # Reject < 6px resting jitter
    res_tiny = detect_closed_loop([(100 + (i % 2), 100) for i in range(15)])
    assert res_tiny.is_loop is False

    # Reject < 10 points gap
    res_short = detect_closed_loop([(100 + i * 5, 100) for i in range(8)] + [(100, 100)])
    assert res_short.is_loop is False

    # Reject > 22px open end
    res_open = detect_closed_loop([(100 + 60 * math.cos(t), 100 + 60 * math.sin(t)) for t in np.linspace(0, 1.4 * math.pi, 24)])
    assert res_open.is_loop is False

    # Reject < 110px polyline perimeter (small 20x20 box -> 80px)
    small_box = (
        [(100 + k, 100) for k in range(0, 21, 5)]
        + [(120, 100 + k) for k in range(5, 21, 5)]
        + [(120 - k, 120) for k in range(5, 21, 5)]
        + [(100, 120 - k) for k in range(5, 21, 5)]
    )
    assert detect_closed_loop(small_box).is_loop is False

    # Reject < 0.30 area_ratio skinny swipe
    skinny = [(100 + i * 8, 100) for i in range(14)] + [(100 + (13 - i) * 8, 102) for i in range(14)]
    assert detect_closed_loop(skinny).is_loop is False

    # Accept crisp closed circle (r=60px, 28 points)
    angles = np.linspace(0, 2 * math.pi, 28, endpoint=True)
    circle_pts = [(200.0 + 60.0 * math.cos(a), 200.0 + 60.0 * math.sin(a)) for a in angles]
    res_ok = detect_closed_loop(circle_pts)
    assert res_ok.is_loop is True
    assert res_ok.area_ratio >= 0.30
    assert res_ok.polyline_len >= 110.0

    # Composite glow onto PIL image
    base = Image.new("RGB", (200, 200), (10, 10, 10))
    local_pts = [(100 + 40 * math.cos(a), 100 + 40 * math.sin(a)) for a in angles]
    comp = composite_loop_on_image(base, local_pts)
    assert comp.size == (200, 200)
    assert comp.getpixel((140, 100)) != (10, 10, 10)

    # Offscreen rendering of DesktopCanvasOverlay, GuideCaptionPill, ClearAllPill
    canvas = DesktopCanvasOverlay()
    canvas.start_alt_s_tracking()
    canvas._snapped_loop = res_ok
    assert not canvas.grab().isNull()
    canvas.finish_alt_s_tracking()
    canvas.clear_trail()

    pill = GuideCaptionPill()
    pill.set_step(1, 3, "Click Export to continue", wait_mode="click")
    assert "STEP 1 OF 3" in pill.step_lbl.text()
    assert not pill.grab().isNull()
    pill.close()

    clear_pill = ClearAllPill()
    clear_pill.update_count(3)
    assert "3" in clear_pill.btn.text()
    assert not clear_pill.grab().isNull()
    clear_pill.close()


# ---------------------------------------------------------------------------
# 4. Overlay Manager: max_overlays=4, Clear-all Pill, image_card, guide_checklist
# ---------------------------------------------------------------------------
def test_overlay_manager_max4_clear_pill_image_and_checklist():
    _ensure_qapp()
    from orchestra.ui.overlay_manager import FloatingOverlayManager

    mgr = FloatingOverlayManager(max_overlays=4)
    try:
        for idx in range(5):
            mgr.spawn_widget({
                "id": f"ov_{idx}",
                "type": "text_box",
                "title": f"Note {idx}",
                "data": {"body": f"Body #{idx}"},
            })
        assert len(mgr._overlays) == 4
        assert "ov_0" not in mgr._overlays
        assert "ov_4" in mgr._overlays
        assert mgr._clear_pill is not None and mgr._clear_pill.isVisible()

        img_ov = mgr.spawn_widget({
            "id": "ov_img",
            "type": "image_card",
            "title": "Diagram Preview",
            "data": {"image_base64": _tiny_png_b64(), "caption": "Bayer dither test", "dither": True},
        })
        assert img_ov is not None
        assert not img_ov.grab().isNull()

        chk_ov = mgr.spawn_widget({
            "id": "ov_chk",
            "type": "guide_checklist",
            "title": "Export Flow",
            "data": {
                "steps": [
                    {"label": "Open menu", "status": "ok"},
                    {"label": "Click Export", "status": "now"},
                    {"label": "Confirm file", "status": "bad", "reason": "Dialog hidden"},
                ]
            },
        })
        assert chk_ov is not None
        labels_text = " ".join(lbl.text() for lbl in chk_ov.findChildren(QLabel))
        assert "1 OF 3 COMPLETE" in labels_text
        assert "Dialog hidden" in labels_text
        assert not chk_ov.grab().isNull()

        mgr.close_all()
        assert len(mgr._overlays) == 0
        assert not mgr._clear_pill.isVisible()
    finally:
        mgr.close_all()


# ---------------------------------------------------------------------------
# 5. Setup Wizard (Interactive Circle Pad + Steps) & Paginated Settings Dialog
# ---------------------------------------------------------------------------
def test_setup_wizard_and_settings_dialog():
    _ensure_qapp()
    from orchestra.config import settings
    from orchestra.ui.dialogs import SettingsDialog
    from orchestra.ui.setup_wizard import SetupWizardDialog

    wiz = SetupWizardDialog(active_character_id="darki")
    try:
        wiz._go_to_step(2, play_anim=False)
        assert wiz.step_tag.text() == "STEP 3 OF 4"

        # Simulate drawing a closed circle on CirclePracticePad
        verified = []
        wiz.practice_pad.loop_verified.connect(lambda r: verified.append(r))
        pad = wiz.practice_pad
        cx, cy = 80.0, 56.0
        pts = [(cx + 38.0 * math.cos(a), cy + 38.0 * math.sin(a)) for a in np.linspace(0, 2 * math.pi, 26, endpoint=True)]
        press = QMouseEvent(
            QEvent.Type.MouseButtonPress,
            QPointF(pts[0][0], pts[0][1]),
            QPointF(pts[0][0], pts[0][1]),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        pad.mousePressEvent(press)
        for px, py in pts[1:]:
            mv = QMouseEvent(
                QEvent.Type.MouseMove,
                QPointF(px, py),
                QPointF(px, py),
                Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            pad.mouseMoveEvent(mv)
        assert len(verified) == 1 and verified[0] >= 0.30
        assert "VERIFIED" in wiz.loop_status_lbl.text()

        # Finish wizard step 4 -> emits setup_completed
        wiz._go_to_step(3, play_anim=False)
        assert wiz.next_btn.text() == "FINISH"
        completed_payloads = []
        wiz.setup_completed.connect(lambda d: completed_payloads.append(d))
        wiz.wiz_name_input.setText("Tester")
        orig_name = settings.user_name
        orig_wiz = settings.wizard_completed
        try:
            wiz._on_next()
            assert len(completed_payloads) == 1
            assert completed_payloads[0]["wizard_completed"] is True
            assert completed_payloads[0]["user_name"] == "Tester"
        finally:
            settings.user_name = orig_name
            settings.wizard_completed = orig_wiz
    finally:
        wiz.close()

    # SettingsDialog: paginated AI providers + PixelSwitch persistence
    dlg = SettingsDialog()
    orig_sfx = settings.ui_sound_effects_enabled
    orig_tint = settings.character_tint_enabled
    try:
        assert dlg.page_lbl.text() == "PAGE 1 OF 2"
        dlg.next_page_btn.click()
        assert dlg.page_lbl.text() == "PAGE 2 OF 2"
        assert dlg.provider_stack.currentIndex() == 1
        dlg.prev_page_btn.click()
        assert dlg.page_lbl.text() == "PAGE 1 OF 2"
        assert dlg.provider_stack.currentIndex() == 0

        dlg.sfx_checkbox.setChecked(False)
        dlg.tint_checkbox.setChecked(True)
        with patch.object(dlg, "_post_best_effort", return_value=SimpleNamespace(status_code=200)) as mock_post:
            dlg._on_save()
            assert settings.ui_sound_effects_enabled is False
            assert settings.character_tint_enabled is True
            posted_settings = mock_post.call_args_list[0].args[1]
            assert posted_settings["ui_sound_effects_enabled"] is False
            assert posted_settings["character_tint_enabled"] is True
    finally:
        settings.ui_sound_effects_enabled = orig_sfx
        settings.character_tint_enabled = orig_tint
        dlg.close()


# ---------------------------------------------------------------------------
# 6. GuideRunner: UIA Match -> Vision/OCR Fallback -> Checklist Sync
# ---------------------------------------------------------------------------
def test_guide_runner_uia_vision_fallback_and_checklist_sync():
    _ensure_qapp()
    from orchestra.ui.desktop_canvas_overlay import DesktopCanvasOverlay
    from orchestra.ui.guide_runner import GuideRunner
    from orchestra.ui.overlay_manager import FloatingOverlayManager

    canvas = DesktopCanvasOverlay()
    mgr = FloatingOverlayManager(max_overlays=4)
    runner = GuideRunner(canvas=canvas, overlay_manager=mgr)

    try:
        wt_payload = {
            "id": "demo_guide",
            "title": "Export Project",
            "app_hint": "DemoApp",
            "beats": [
                {"say": "Click Export button", "target_hint": "Export", "label": "Export", "wait": "click"},
                {"say": "Click Confirm", "target_hint": "Confirm", "label": "Confirm", "wait": "none"},
            ],
        }

        finished_events = []
        runner.walkthrough_finished.connect(lambda ok: finished_events.append(ok))

        # Beat 1 matches UIA element; Beat 2 misses UIA -> falls back to /api/vision/locate_target
        uia_calls = {"count": 0}

        def _fake_uia(_query):
            uia_calls["count"] += 1
            if uia_calls["count"] == 1:
                return [{"name": "Export PDF", "rect": {"left": 100, "top": 120, "right": 220, "bottom": 160}}]
            return []

        def _fake_post(_url, json=None, timeout=None):
            hint = (json or {}).get("target_hint")
            if hint == "Confirm":
                return SimpleNamespace(status_code=200, json=lambda: {"found": True, "rect": [300, 320, 90, 32]})
            return SimpleNamespace(status_code=200, json=lambda: {"found": False, "rect": None})

        with patch("orchestra.tools.uia_explorer.get_clickable_elements", side_effect=_fake_uia), \
             patch("orchestra.ui.guide_runner.requests.post", side_effect=_fake_post):
            assert runner.start_walkthrough(wt_payload) is True
            assert runner.is_active is True
            assert runner._target_rect is not None
            assert runner._step_statuses == ["now", "todo"]

            # Checklist card spawned in FloatingOverlayManager
            ov = mgr._overlays.get("guide_demo_guide")
            assert ov is not None
            assert ov.widget_type == "guide_checklist"

            # Advance to Beat 2 -> resolved via Vision/OCR fallback
            runner.advance_beat()
            assert runner._step_statuses == ["ok", "now"]
            assert runner._target_rect is not None

            # Finish final beat
            runner.advance_beat()
            assert runner.is_active is False
            assert runner._step_statuses == ["ok", "ok"]
            assert finished_events == [True]

        # Test missing target sets 'bad' status with explanation
        with patch("orchestra.tools.uia_explorer.get_clickable_elements", return_value=[]), \
             patch("orchestra.ui.guide_runner.requests.post", return_value=SimpleNamespace(status_code=200, json=lambda: {"found": False})):
            wt_miss = {
                "title": "Missing Target Test",
                "app_hint": "DemoApp",
                "beats": [{"say": "Locate hidden control", "target_hint": "NonExistentBtn"}],
            }
            assert runner.start_walkthrough(wt_miss) is True
            assert runner._step_statuses[0] == "bad"
            assert "not visible" in runner._step_reasons[0].lower()
            runner.stop()
            assert finished_events[-1] is False
    finally:
        runner.stop(emit_signal=False)
        mgr.close_all()
        if runner._caption_pill is not None:
            runner._caption_pill.close()


# ---------------------------------------------------------------------------
# 7. Generative UI Walkthrough Parsing & STTEngine Audio Level Meter
# ---------------------------------------------------------------------------
def test_generative_ui_walkthrough_extraction_and_stt_level():
    from orchestra.generative_ui import GenerativeStreamParser, extract_ui_outputs_from_response
    from orchestra.voice.stt_engine import STTEngine

    raw_text = (
        "Follow these steps.\n"
        "<ui_widget>"
        '{"name":"guide_walkthrough","arguments":{"title":"Settings Tour","app_hint":"Settings",'
        '"beats":[{"say":"Open Privacy","target_hint":"Privacy","wait":"click"}]}}'
        "</ui_widget>"
    )
    prose, widgets, walkthroughs = extract_ui_outputs_from_response(raw_text)
    assert prose == "Follow these steps."
    assert widgets == []
    assert len(walkthroughs) == 1
    assert walkthroughs[0]["title"] == "Settings Tour"
    assert walkthroughs[0]["beats"][0]["target_hint"] == "Privacy"

    parser = GenerativeStreamParser()
    evs = parser.feed_tool_call(
        "guide_walkthrough",
        {"title": "Quick Flow", "beats": [{"say": "Tap Save", "target_hint": "Save"}]},
        call_id="g_test",
    )
    assert len(evs) == 1
    assert evs[0]["type"] == "tool_call"
    assert evs[0]["walkthrough"]["id"] == "g_test"

    stt = STTEngine()
    assert stt.current_audio_level == 0.0
    stt._set_audio_level(0.08)
    assert 0.2 <= stt.current_audio_level <= 1.0
    stt._set_audio_level(0.0)
    assert stt.current_audio_level < 0.85


# ---------------------------------------------------------------------------
# 8. FastAPI Backend: Settings Cyber-HUD Flags & /api/vision/locate_target
# ---------------------------------------------------------------------------
def test_server_settings_and_vision_locate_target():
    import orchestra.server as srv
    from orchestra.config import settings

    route_paths = [getattr(r, "path", None) for r in srv.app.routes]
    assert route_paths.index("/api/desktop/summon") < route_paths.index("/")
    assert route_paths.index("/api/vision/locate_target") < route_paths.index("/")

    orig_sfx = settings.ui_sound_effects_enabled
    orig_tint = settings.character_tint_enabled
    orig_wiz = settings.wizard_completed

    sub_q = srv.event_bus.subscribe()
    try:
        with patch.object(srv, "_persist_env_updates"):
            res = srv.update_app_settings(
                srv.SettingsUpdateRequest(
                    ui_sound_effects_enabled=False,
                    character_tint_enabled=True,
                    wizard_completed=True,
                )
            )
        assert res["success"] is True
        assert res["ui_sound_effects_enabled"] is False
        assert res["character_tint_enabled"] is True
        assert res["wizard_completed"] is True

        got = srv.get_app_settings()
        assert got["ui_sound_effects_enabled"] is False
        assert got["character_tint_enabled"] is True
        assert got["wizard_completed"] is True

        ev = sub_q.get_nowait()
        assert ev["type"] == "settings_changed"
        assert ev["data"]["character_tint_enabled"] is True

        # /api/vision/locate_target: WinRT OCR path first
        b64_img = _tiny_png_b64(120, 80)
        with patch.object(srv, "_winrt_ocr_locate_in_png", return_value=[14, 22, 64, 24]):
            loc = srv.api_vision_locate_target(
                srv.LocateTargetRequest(target_hint="Export", app_hint="App", image_base64=b64_img)
            )
            assert loc["found"] is True
            assert loc["method"] == "ocr"
            assert loc["rect"] == [14, 22, 64, 24]

        # /api/vision/locate_target: Vision LLM JSON fallback when OCR misses
        fake_res = SimpleNamespace(content='{"found": true, "bbox": [18, 28, 72, 26]}')
        with patch.object(srv, "_winrt_ocr_locate_in_png", return_value=None), \
             patch.object(srv.router, "route_text", return_value=(fake_res, None)):
            loc2 = srv.api_vision_locate_target(
                srv.LocateTargetRequest(target_hint="Settings", app_hint="App", image_base64=b64_img)
            )
            assert loc2["found"] is True
            assert loc2["method"] == "vision"
            assert loc2["rect"] == [18, 28, 72, 26]
    finally:
        srv.event_bus.unsubscribe(sub_q)
        settings.ui_sound_effects_enabled = orig_sfx
        settings.character_tint_enabled = orig_tint
        settings.wizard_completed = orig_wiz


def test_windows_allow_user_screenshots_by_default_and_exclude_only_temporarily():
    _ensure_qapp()
    from orchestra.ui.chat_popup import ChatBubblePopup
    from orchestra.ui.pixel_theme import temporary_capture_exclusion
    from orchestra.ui.speech_callout import SpeechCalloutBubble

    callout = SpeechCalloutBubble()
    with patch.object(ChatBubblePopup, "load_recent_history", lambda self: None):
        popup = ChatBubblePopup()
        try:
            callout.show()
            popup.show()
            # Visible robot/chat/callout windows must NOT stay WDA-excluded so user screenshots capture them
            assert getattr(callout, "_wda_excluded", False) is False
            assert getattr(popup, "_wda_excluded", False) is False

            # Context manager exits cleanly even under offscreen QPA
            with temporary_capture_exclusion():
                pass
            assert getattr(callout, "_wda_excluded", False) is False
            assert getattr(popup, "_wda_excluded", False) is False
        finally:
            callout.close()
            popup.close()

