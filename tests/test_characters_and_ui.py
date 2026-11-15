"""
OrchestraAI — Multi-Character Persona, Voice, EventBus & UI Tests
===================================================================
Covers Milestone 0 + Milestone 1 upgrades:
  1. 3-character registry (J.A.R.V.I.S., DARKI, Aiko) + custom manifests + SQLite persistence.
  2. High-IQ & temporal awareness invariants enforced across every persona prompt.
  3. STTEngine Groq key resolution fix, flush_and_transcribe(), TTSEngine.set_voice(), LiveVoiceSession sync.
  4. FastAPI route precedence & handlers: /api/character, /api/character/{id}/customize, /api/status, /api/chat vision image_base64 & character_id, Web UI static assets.
  5. EventBus SSE pub/sub & formatting.
  6. Modular PyQt6 widgets (CharacterStageWidget modes, CharacterSwitcherPopup, ChatBubblePopup, SpeechCalloutBubble, DarkiFloatingWidget via orchestra.ui) & generated transparent PNG assets.
"""

import base64
import io
import json
import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException
from PIL import Image

from orchestra.api_keys_manager import CustomKeyEntry, custom_keys_manager
from orchestra.characters.models import CharacterProfile, build_character_system_prompt
from orchestra.characters.registry import BUILTIN_CHARACTERS, CharacterRegistry
from orchestra.classifier import ClassificationResult
from orchestra.config import TaskType, settings
from orchestra.events import EventBus
from orchestra.memory.database import MemoryDatabase
from orchestra.memory.session_memory import SessionMemory
from orchestra.memory.user_profile import UserProfileMemory
from orchestra.providers.base import GenerationResult
from orchestra.router import RoutingDecision


class TestCharacterRegistryAndPrompts:
    """Tests for J.A.R.V.I.S., DARKI, Aiko & user-extensible manifests."""

    def test_builtin_flagship_characters_present(self):
        assert set(BUILTIN_CHARACTERS.keys()) >= {"jarvis", "darki", "anime"}
        assert BUILTIN_CHARACTERS["jarvis"].render_mode == "hud_rings"
        assert BUILTIN_CHARACTERS["darki"].render_mode == "webp"
        assert BUILTIN_CHARACTERS["anime"].render_mode == "sprite"
        assert BUILTIN_CHARACTERS["anime"].name == "Aiko"

    def test_build_system_prompt_preserves_temporal_and_iq_invariants(self):
        temporal = "2026-11-10 19:30:00 (Tuesday, Evening)"
        for _cid, prof in BUILTIN_CHARACTERS.items():
            prompt = build_character_system_prompt(prof, temporal_ctx=temporal, user_name="Suyash")
            assert prof.name in prompt
            assert temporal in prompt
            assert "Good morning" in prompt  # temporal greeting guard present
            assert "Suyash" in prompt
            assert "High-Intelligence" in prompt
            assert "Do NOT announce the hour" in prompt
            assert "notice late-night work streaks" not in prompt

        concise_prof = BUILTIN_CHARACTERS["jarvis"]
        concise_copy = CharacterProfile(**{**concise_prof.to_dict(), "verbosity": "concise"})
        assert "1 to 3 short sentences" in build_character_system_prompt(concise_copy, temporal)

    def test_sqlite_persistence_and_customization(self, tmp_path: Path):
        db = MemoryDatabase(tmp_path / "char_test.db")
        manifests_dir = tmp_path / "manifests"
        manifests_dir.mkdir()

        reg1 = CharacterRegistry(manifests_dir=manifests_dir, db=db)
        assert reg1.get_active().id == "darki"

        reg1.set_active("jarvis")
        updated = reg1.update_customization(
            "anime",
            {
                "name": "Aiko-Chan",
                "accent": "#A78BFA",
                "verbosity": "detailed",
                "edge_voice": "en-US-JennyNeural",
            },
        )
        assert updated.name == "Aiko-Chan"
        assert updated.theme["accent"] == "#A78BFA"
        assert "aiko-chan" in updated.wake_phrases

        # Fresh instance loads same state from SQLite
        reg2 = CharacterRegistry(manifests_dir=manifests_dir, db=db)
        assert reg2.get_active().id == "jarvis"
        reloaded_anime = reg2.get_character("anime")
        assert reloaded_anime is not None
        assert reloaded_anime.name == "Aiko-Chan"
        assert reloaded_anime.theme["accent"] == "#A78BFA"
        assert reloaded_anime.verbosity == "detailed"
        assert reloaded_anime.edge_voice == "en-US-JennyNeural"

    def test_loads_custom_manifest_json(self, tmp_path: Path):
        db = MemoryDatabase(tmp_path / "manifest_test.db")
        manifests_dir = tmp_path / "manifests"
        manifests_dir.mkdir()
        (manifests_dir / "roamie_fox.json").write_text(
            json.dumps({
                "id": "roamie_fox",
                "name": "Kitsune",
                "role_badge": "Study Sprint Buddy",
                "render_mode": "sprite",
                "theme": {"accent": "#F59E0B"},
                "wake_phrases": ["hey kitsune", "kitsune"],
            }),
            encoding="utf-8",
        )
        reg = CharacterRegistry(manifests_dir=manifests_dir, db=db)
        fox = reg.get_character("roamie_fox")
        assert fox is not None
        assert fox.is_custom is True
        assert fox.name == "Kitsune"
        assert fox.theme["accent"] == "#F59E0B"


class TestVoiceAndConfigFixes:
    """Verifies STT Groq key fix, TTS hot voice switch, LiveVoiceSession sync & user_name."""

    def test_settings_has_user_name(self):
        assert hasattr(settings, "user_name")
        assert isinstance(settings.user_name, str)
        assert len(settings.user_name) > 0

    def test_stt_resolve_groq_api_key_without_attribute_error(self):
        from orchestra.voice.stt_engine import STTEngine, _resolve_groq_api_key

        stt = STTEngine()
        orig_keys = list(custom_keys_manager._keys)
        try:
            custom_keys_manager._keys = [
                CustomKeyEntry(id="g1", key="gsk_test_priority_key", provider="groq", priority=1, is_active=True)
            ]
            assert stt._resolve_groq_api_key() == "gsk_test_priority_key"
            assert _resolve_groq_api_key() == "gsk_test_priority_key"

            custom_keys_manager._keys = []
            with patch("orchestra.config.api_keys") as mock_ak:
                mock_ak.groq = "gsk_env_key"
                assert stt._resolve_groq_api_key() == "gsk_env_key"
        finally:
            custom_keys_manager._keys = orig_keys

        stt.flush_and_transcribe()
        assert stt._flush_requested.is_set()

    def test_tts_and_live_session_character_hot_swap(self):
        from orchestra.voice.tts_engine import TTSEngine
        from orchestra.voice.live_session import LiveVoiceSession

        tts = TTSEngine(voice_name="am_adam", edge_voice="en-US-GuyNeural")
        tts.set_voice(voice_name="bm_george", edge_voice="en-GB-RyanNeural")
        assert tts.voice_name == "bm_george"
        assert tts.edge_voice == "en-GB-RyanNeural"

        session = LiveVoiceSession(on_command=lambda t: t)
        session.update_character(
            name="Aiko",
            wake_phrases=["hey aiko", "aiko"],
            kokoro_voice="af_heart",
            edge_voice="en-US-AvaNeural",
        )
        assert session.tts.voice_name == "af_heart"
        assert session.tts.edge_voice == "en-US-AvaNeural"
        is_wake, cmd = session._extract_wake_command("Hey Aiko summarize this page")
        assert is_wake is True
        assert cmd == "summarize this page"


class TestEventBusAndServerAPIs:
    """Tests FastAPI character routes, SSE formatting, static serving & vision chat forwarding."""

    def test_event_bus_pub_sub_and_format(self):
        bus = EventBus()
        q = bus.subscribe()
        try:
            env = bus.emit("character_changed", {"active": {"id": "jarvis"}})
            received = q.get_nowait()
            assert received["type"] == "character_changed"
            assert received["data"]["active"]["id"] == "jarvis"
            sse = bus.format_sse(env)
            assert sse.startswith("id: ")
            assert "event: character_changed" in sse
            assert sse.endswith("\n\n")
        finally:
            bus.unsubscribe(q)

    def test_character_endpoints_status_and_chat_forwarding(self, tmp_path: Path):
        import orchestra.server as srv

        orig_active = srv.character_registry.get_active().id
        orig_db = srv.character_registry._db
        orig_mem = srv.memory
        orig_profile = srv.profile_memory

        test_db = MemoryDatabase(tmp_path / "server_chars.db")
        srv.character_registry.attach_db(test_db)
        temp_mem = SessionMemory()
        temp_mem.db = test_db
        srv.memory = temp_mem
        srv.profile_memory = UserProfileMemory(db=test_db)

        sub_q = srv.event_bus.subscribe()
        try:
            # 0. Verify FastAPI API routes registered BEFORE static catch-all "/" mount
            route_paths = [getattr(r, "path", None) for r in srv.app.routes]
            assert "/api/character" in route_paths
            assert "/api/character/{character_id}/customize" in route_paths
            assert "/api/events" in route_paths
            static_mount_idx = next(
                i for i, r in enumerate(srv.app.routes)
                if getattr(r, "name", None) == "static"
            )
            assert route_paths.index("/api/character") < static_mount_idx
            assert route_paths.index("/api/events") < static_mount_idx

            # 1. GET /api/character
            body = srv.get_characters()
            assert body["active"]["id"] == "darki"
            assert {c["id"] for c in body["characters"]} >= {"jarvis", "darki", "anime"}

            # 2. POST /api/character -> jarvis & SSE event emitted
            res_sel = srv.select_character(srv.CharacterSelectRequest(character_id="jarvis"))
            assert res_sel["success"] is True
            assert res_sel["active"]["id"] == "jarvis"
            emitted = sub_q.get_nowait()
            assert emitted["type"] == "character_changed"
            assert emitted["data"]["active"]["id"] == "jarvis"

            # Unknown ID raises HTTP 404
            with pytest.raises(HTTPException) as exc_info:
                srv.select_character(srv.CharacterSelectRequest(character_id="nonexistent_char"))
            assert exc_info.value.status_code == 404

            # 3. GET /api/status includes active_character
            with patch.object(srv, "get_local_ip", return_value="127.0.0.1"):
                status_body = srv.get_status()
            assert status_body["active_character"]["id"] == "jarvis"

            # 4. POST /api/character/anime/customize
            res_cust = srv.customize_character(
                "anime",
                srv.CharacterCustomizeRequest(name="Aiko", accent="#EC4899", verbosity="concise"),
            )
            assert res_cust["success"] is True
            assert res_cust["updated"]["theme"]["accent"] == "#EC4899"

            # 5. Chat with image_base64 & character_id forwarding
            img = Image.new("RGBA", (32, 32), (244, 114, 182, 255))
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            b64 = base64.b64encode(buf.getvalue()).decode("ascii")
            data_url = f"data:image/png;base64,{b64}"

            mock_result = GenerationResult(
                content="Looks like a pink sample canvas!",
                model_used="mock-vision",
                provider="gemini",
                latency_ms=42.0,
            )
            mock_decision = RoutingDecision(
                task_type=TaskType.GENERAL,
                primary_model="gemini-pro",
                primary_provider="gemini",
                fallback_model="groq-llama",
                fallback_provider="groq",
                model_actually_used="mock-vision",
                provider_actually_used="gemini",
                classification_confidence=0.98,
                classification_reasoning="General query",
            )
            mock_cls = ClassificationResult(
                task_type=TaskType.GENERAL,
                confidence=0.98,
                reasoning="General query",
            )

            with patch.object(srv.classifier, "classify", return_value=mock_cls), \
                 patch.object(srv.router, "route_text", return_value=(mock_result, mock_decision)) as mock_route:
                chat_res = srv.chat(
                    srv.ChatRequest(
                        prompt="What color is this image?",
                        character_id="anime",
                        image_base64=data_url,
                    )
                )
                assert chat_res.success is True
                assert "pink" in chat_res.content.lower()
                call_kwargs = mock_route.call_args.kwargs
                assert isinstance(call_kwargs["image_data"], bytes)
                assert call_kwargs["image_data"].startswith(b"\x89PNG")
                assert "Aiko" in call_kwargs["system_prompt"]

            # 6. Web UI deprecated in favor of native desktop application
            assert not (srv.static_dir / "index.html").exists()
            assert not (srv.static_dir / "app.js").exists()
        finally:
            srv.event_bus.unsubscribe(sub_q)
            srv.memory = orig_mem
            srv.profile_memory = orig_profile
            srv.character_registry.attach_db(orig_db)
            try:
                srv.character_registry.set_active(orig_active)
            except Exception:
                pass


class TestCharacterAssetsAndDesktopUI:
    """Verifies generated transparent sprite PNGs and offscreen PyQt6 rendering."""

    def test_transparent_character_assets_exist_and_have_alpha(self):
        static_chars = Path(__file__).resolve().parent.parent / "orchestra" / "static" / "characters"
        expected = [
            static_chars / "jarvis" / "emblem.png",
            static_chars / "anime" / "idle.png",
            static_chars / "anime" / "listening.png",
            static_chars / "anime" / "thinking.png",
            static_chars / "anime" / "happy.png",
            static_chars / "anime" / "approval.png",
        ]
        for path in expected:
            assert path.exists(), f"Missing character asset: {path}"
            with Image.open(path) as im:
                assert im.mode == "RGBA", f"Expected RGBA PNG at {path}, got {im.mode}"
                assert im.width >= 256 and im.height >= 256
                # Top-left corner must be transparent background cutout
                assert im.getpixel((0, 0))[3] == 0

        # Removed floating HI / DONE / APPROVE? bubble overlays
        static_root = static_chars.parent
        for removed_bubble in ("hi_bubble.png", "done_bubble.png", "approve_bubble.png"):
            assert not (static_root / removed_bubble).exists(), f"Bubble asset should be removed: {removed_bubble}"
        assert "bubbles" not in BUILTIN_CHARACTERS["darki"].assets

    def test_qt_offscreen_multi_character_rendering_and_facade(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        import orchestra.ui as facade

        # Package exports
        for sym in (
            "DarkiFloatingWidget",
            "CharacterStageWidget",
            "RobotWidget",
            "CharacterSwitcherPopup",
            "ChatBubblePopup",
            "HoldToTalkButton",
            "SpeechCalloutBubble",
            "parse_edited_fields",
        ):
            assert hasattr(facade, sym)

        app = QApplication.instance() or QApplication([])
        assert app is not None

        # CharacterStageWidget renders cleanly in all 3 modes without HI / DONE / APPROVE? badges
        stage = facade.CharacterStageWidget(size=150)
        for cid in ("jarvis", "darki", "anime"):
            prof = BUILTIN_CHARACTERS[cid].to_dict()
            stage.set_character(prof)
            for st in ("idle", "listening", "thinking", "speaking", "success", "approval"):
                stage.set_state(st)
                pix = stage.grab()
                assert not pix.isNull()
                assert pix.width() == 150

        mock_painter = MagicMock()
        for suppressed_state in ("greeting", "success", "approval"):
            stage.set_state(suppressed_state)
            stage._draw_state_badge(mock_painter, 75, 10)
        mock_painter.drawText.assert_not_called()

        mock_painter_active = MagicMock()
        for active_state in ("listening", "thinking", "speaking", "error"):
            stage.set_state(active_state)
            stage._draw_state_badge(mock_painter_active, 75, 10)
        rendered_badges = [call.args[-1] for call in mock_painter_active.drawText.call_args_list]
        assert rendered_badges == ["LISTENING...", "THINKING...", "SPEAKING...", "ALERT"]

        stage._hover_timer.stop()
        stage._blink_timer.stop()
        stage.close()

        # Theme & switcher widgets instantiate & theme cleanly
        with patch.object(facade.ChatBubblePopup, "load_recent_history", lambda self: None):
            popup = facade.ChatBubblePopup()
            popup.apply_character_theme(BUILTIN_CHARACTERS["anime"].to_dict())
            assert "Aiko" in popup.title_label.text()
            popup.close()

        switcher = facade.CharacterSwitcherPopup()
        switcher.load_and_render(
            [BUILTIN_CHARACTERS[k].to_dict() for k in ("jarvis", "darki", "anime")],
            active_id="jarvis",
        )
        assert switcher.list_container.count() == 3
        switcher.close()

        # Full DarkiFloatingWidget instantiates cleanly without duplicate method shadowing
        with patch.object(facade.BackendEventListener, "start", lambda self: None), \
             patch.object(facade.DarkiFloatingWidget, "_sync_characters_from_server", lambda self: None), \
             patch.object(facade.DarkiFloatingWidget, "_speak_startup_greeting", lambda self: None), \
             patch.object(facade.ChatBubblePopup, "load_recent_history", lambda self: None):
            w = facade.DarkiFloatingWidget()
            w._on_character_payload({
                "characters": [BUILTIN_CHARACTERS[k].to_dict() for k in ("jarvis", "darki", "anime")],
                "active": BUILTIN_CHARACTERS["jarvis"].to_dict(),
            })
            assert w._active_character["id"] == "jarvis"
            w.activate_popup("check status")
            assert w.chat_popup.input_field.text() == "check status"
            w.robot._hover_timer.stop()
            w.robot._blink_timer.stop()
            w.cleanup()
            w.close()

        # Field parser works via facade
        parsed = facade.parse_edited_fields("To: alice@example.com\nSubject: Sync\n\nHello!")
        assert parsed["to"] == "alice@example.com"
        assert parsed["subject"] == "Sync"
        assert parsed["body"] == "Hello!"

    def test_speech_callout_collapse_on_ask_and_click_to_open_chat(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtCore import QPoint, QPointF, Qt
        from PyQt6.QtGui import QMouseEvent
        from PyQt6.QtWidgets import QApplication
        import orchestra.ui as facade

        app = QApplication.instance() or QApplication([])
        assert app is not None
        assert hasattr(facade, "SpeechCalloutBubble")

        # 1. SpeechCalloutBubble streams text cleanly, renders tail both sides & emits expand on click
        callout = facade.SpeechCalloutBubble()
        callout.apply_character_theme(BUILTIN_CHARACTERS["jarvis"].to_dict())
        callout.set_tail_side("left")
        callout.show_message("**A black hole** is a collapsed star with gravity so strong.")
        assert callout._type_timer.isActive()
        assert callout._full_text == "A black hole is a collapsed star with gravity so strong."
        # Paint check (does not produce null pixmap)
        pix_left = callout.grab()
        assert not pix_left.isNull() and pix_left.width() > 250

        # Click mid-type completes full text immediately instead of discarding answer
        press_ev = QMouseEvent(
            QMouseEvent.Type.MouseButtonPress,
            QPointF(80, 40),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        callout.mousePressEvent(press_ev)
        assert not callout._type_timer.isActive()
        assert callout._text_label.text() == callout._full_text

        # Second click expands full chat
        expanded = []
        callout.expand_requested.connect(lambda: expanded.append(True))
        callout.set_tail_side("right")
        callout.mousePressEvent(press_ev)
        assert expanded == [True]
        assert not callout.isVisible()
        callout.close()

        # 2. DarkiFloatingWidget: sending inside open chat_popup stays open (no auto-close on send);
        #    clicking outside closes it; background/collapsed commands answer in speech_callout
        with patch.object(facade.BackendEventListener, "start", lambda self: None), \
             patch.object(facade.DarkiFloatingWidget, "_sync_characters_from_server", lambda self: None), \
             patch.object(facade.DarkiFloatingWidget, "_speak_startup_greeting", lambda self: None), \
             patch.object(facade.ChatBubblePopup, "load_recent_history", lambda self: None):
            w = facade.DarkiFloatingWidget()
            w._on_character_payload({
                "characters": [BUILTIN_CHARACTERS[k].to_dict() for k in ("jarvis", "darki", "anime")],
                "active": BUILTIN_CHARACTERS["jarvis"].to_dict(),
            })
            w.show()

            # Simulated click with 3px jitter opens chat_popup reliably
            p0 = w.mapToGlobal(w.rect().center())
            p_jitter = p0 + QPoint(3, 1)
            w.mousePressEvent(QMouseEvent(
                QMouseEvent.Type.MouseButtonPress, QPointF(w.rect().center()), QPointF(p0),
                Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
            ))
            w.mouseMoveEvent(QMouseEvent(
                QMouseEvent.Type.MouseMove, QPointF(w.rect().center()) + QPointF(3, 1), QPointF(p_jitter),
                Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
            ))
            w.mouseReleaseEvent(QMouseEvent(
                QMouseEvent.Type.MouseButtonRelease, QPointF(w.rect().center()) + QPointF(3, 1), QPointF(p_jitter),
                Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
            ))
            assert w.chat_popup.isVisible()

            # Asking a question inside chat_popup MUST keep chat_popup open (no auto-close)
            with patch.object(w, "_worker") as _unused, patch("orchestra.ui.floating_widget.ChatWorker.start", lambda self: None):
                w._handle_chat_payload("What is a black hole?", "")
            assert w.chat_popup.isVisible()
            assert not w.speech_callout.isVisible()

            w._on_chat_response({"content": "A black hole is a region of spacetime where gravity traps everything.", "options": []})
            assert w.chat_popup.isVisible()
            assert not w.speech_callout.isVisible()
            assert any("black hole" in m.get("text", "") for m in w.chat_popup.chat_history)

            # Clicking outside (WindowDeactivate) closes chat_popup cleanly; collapsed voice command uses speech_callout
            from PyQt6.QtCore import QEvent
            app.sendEvent(w.chat_popup, QEvent(QEvent.Type.WindowDeactivate))
            assert not w.chat_popup.isVisible()

            with patch.object(w, "_worker") as _unused2, patch("orchestra.ui.floating_widget.ChatWorker.start", lambda self: None):
                w.submit_command("What is a neutron star?")
            assert not w.chat_popup.isVisible()
            assert w.speech_callout.isVisible()
            assert w.speech_callout._is_thinking is True

            w._on_chat_response({"content": "A neutron star is the collapsed core of a massive supergiant star.", "options": []})
            assert w.speech_callout.isVisible()
            assert "neutron star" in w.speech_callout._full_text

            # Clicking robo again opens chat_popup & hides speech_callout
            w.activate_popup()
            assert w.chat_popup.isVisible()
            assert not w.speech_callout.isVisible()

            w.robot._hover_timer.stop()
            w.robot._blink_timer.stop()
            w.cleanup()
            w.close()

    def test_no_hover_dock_settings_button_and_click_outside_autoclose(self, tmp_path: Path):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtCore import QEvent, QPointF, Qt
        from PyQt6.QtGui import QEnterEvent, QKeyEvent, QMouseEvent
        from PyQt6.QtWidgets import QApplication
        import orchestra.ui as facade
        import orchestra.server as srv

        app = QApplication.instance() or QApplication([])
        assert app is not None

        # 1. Server /api/settings get & update without touching real .env
        orig_name = settings.user_name
        orig_voice = settings.voice_enabled
        orig_ctx = settings.context_awareness
        orig_srv_voice = srv._voice_enabled
        orig_prof = srv.profile_memory
        db = MemoryDatabase(tmp_path / "settings_srv.db")
        srv.profile_memory = UserProfileMemory(db=db)
        try:
            with patch.object(srv, "_persist_env_updates") as mock_persist:
                updated = srv.update_app_settings(
                    srv.SettingsUpdateRequest(
                        user_name="Tester",
                        voice_enabled=True,
                        context_awareness=False,
                    )
                )
                assert updated["success"] is True
                assert updated["user_name"] == "Tester"
                assert updated["voice_enabled"] is True
                assert updated["context_awareness"] is False
                mock_persist.assert_called_once()

                fetched = srv.get_app_settings()
                assert fetched["voice_enabled"] is True
                assert fetched["context_awareness"] is False
        finally:
            settings.user_name = orig_name
            settings.voice_enabled = orig_voice
            settings.context_awareness = orig_ctx
            srv._voice_enabled = orig_srv_voice
            srv.profile_memory = orig_prof

        # 2. Floating widget hover does NOT pop up hover_dock; popup header uses Settings ⚙; outside click closes
        with patch.object(facade.BackendEventListener, "start", lambda self: None), \
             patch.object(facade.DarkiFloatingWidget, "_sync_characters_from_server", lambda self: None), \
             patch.object(facade.DarkiFloatingWidget, "_speak_startup_greeting", lambda self: None), \
             patch.object(facade.ChatBubblePopup, "load_recent_history", lambda self: None):
            w = facade.DarkiFloatingWidget()
            try:
                w.show()
                enter_ev = QEnterEvent(QPointF(60, 60), QPointF(60, 60), QPointF(60, 60))
                w.enterEvent(enter_ev)
                assert not hasattr(w, "hover_dock")

                # Open popup -> header has Settings button (⚙) & no close '✕' button
                w.activate_popup()
                assert w.chat_popup.isVisible()
                assert w.chat_popup.settings_btn.text() == "⚙"
                header_texts = [
                    w.chat_popup.switch_pill.text(),
                    w.chat_popup.expand_btn.text(),
                    w.chat_popup.settings_btn.text(),
                    w.chat_popup.power_btn.text(),
                ]
                assert "✕" not in header_texts

                # Settings request emits cleanly & opens SettingsDialog without blocking
                settings_hits = []
                w.chat_popup.settings_requested.connect(lambda: settings_hits.append(True))
                with patch("orchestra.ui.floating_widget.SettingsDialog.exec", return_value=0) as mock_exec:
                    w.chat_popup.settings_btn.click()
                    assert settings_hits == [True]
                    mock_exec.assert_called_once()

                # While suppressed (e.g. during modal Settings/File dialog), WindowDeactivate keeps popup open
                w.chat_popup.set_auto_close_suppressed(True)
                app.sendEvent(w.chat_popup, QEvent(QEvent.Type.WindowDeactivate))
                assert w.chat_popup.isVisible()

                # Unsuppressed WindowDeactivate (clicking anywhere on screen outside popup) closes popup
                w.chat_popup.set_auto_close_suppressed(False)
                app.sendEvent(w.chat_popup, QEvent(QEvent.Type.WindowDeactivate))
                assert not w.chat_popup.isVisible()

                # Pressing the robo right after click-outside deactivation keeps popup closed (no reopen flicker)
                center = w.rect().center()
                p_global = w.mapToGlobal(center)
                w.mousePressEvent(QMouseEvent(
                    QMouseEvent.Type.MouseButtonPress, QPointF(center), QPointF(p_global),
                    Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                ))
                w.mouseReleaseEvent(QMouseEvent(
                    QMouseEvent.Type.MouseButtonRelease, QPointF(center), QPointF(p_global),
                    Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                ))
                assert not w.chat_popup.isVisible()

                # Escape key also closes chat_popup cleanly
                w.activate_popup()
                assert w.chat_popup.isVisible()
                w.chat_popup.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))
                assert not w.chat_popup.isVisible()

                # SettingsDialog instantiates & updates local settings cleanly without network stalls
                saved_name, saved_voice, saved_ctx = settings.user_name, settings.voice_enabled, settings.context_awareness
                try:
                    dlg = facade.SettingsDialog(
                        active_character=BUILTIN_CHARACTERS["jarvis"].to_dict(),
                        characters=[BUILTIN_CHARACTERS[k].to_dict() for k in ("jarvis", "darki", "anime")],
                        parent=w,
                    )
                    dlg.user_name_input.setText("Aria")
                    dlg.voice_checkbox.setChecked(True)
                    dlg.context_checkbox.setChecked(False)
                    with patch("orchestra.ui.dialogs.requests.post", side_effect=OSError("offline test")):
                        dlg._on_save()
                    assert settings.user_name == "Aria"
                    assert settings.voice_enabled is True
                    assert settings.context_awareness is False
                    dlg.close()
                finally:
                    settings.user_name, settings.voice_enabled, settings.context_awareness = (
                        saved_name, saved_voice, saved_ctx
                    )
            finally:
                w.robot._hover_timer.stop()
                w.robot._blink_timer.stop()
                w.cleanup()
                w.close()
