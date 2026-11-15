"""
OrchestraAI — Multimodal Vision, Hold-to-Talk, Image Attach & Web Parity Tests
==============================================================================
Verifies multimodal vision, PTT voice, image attachment, and removal of Circle & Ask
without needing a live display, real microphone hardware, or Starlette TestClient:
  1. Multimodal Vision routing (Gemini primary -> Groq Llama 4 Scout Vision -> Ollama),
     provider payload adapters (Groq image_url, Ollama images), and /api/chat
     image_base64 handling without SYSTEM_COMMAND hijack.
  2. Hold-to-Talk STTEngine (ptt_mode=True instant capture + empty callback),
     LiveVoiceSession PTT wake-word bypass & clean IDLE recovery, and Win32
     QAbstractNativeEventFilter (Alt+S PTT, Alt+R robot toggle, Alt+C full chat; legacy removed).
  3. Desktop PyQt6 UI (HoldToTalkButton hold vs tap, ChatBubblePopup file attach `📎`,
     qimage_to_png_base64 helper, DarkiFloatingWidget submit flow, capture_btn removed)
     and Web UI parity (named SSE listeners, clipboard/file image_base64, PTT).
"""

import base64
import ctypes
import io
import os
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from PIL import Image

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QPointF, Qt
from PyQt6.QtGui import QColor, QImage, QMouseEvent
from PyQt6.QtWidgets import QApplication

from orchestra.api_keys_manager import CustomKeyEntry, custom_keys_manager
from orchestra.classifier import ClassificationResult
from orchestra.config import MODELS, ProviderName, TaskType
from orchestra.memory.database import MemoryDatabase
from orchestra.memory.session_memory import SessionMemory
from orchestra.memory.user_profile import UserProfileMemory
from orchestra.providers.base import GenerationResult
from orchestra.router import ModelRouter, RoutingDecision


_QAPP_INSTANCE = None


def _ensure_qapp():
    global _QAPP_INSTANCE
    app = QApplication.instance()
    if app is None:
        _QAPP_INSTANCE = QApplication([])
        app = _QAPP_INSTANCE
    return app


def _make_sample_png_bytes(color=(34, 197, 94, 255), size=(24, 24)) -> bytes:
    img = Image.new("RGBA", size, color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class TestMultimodalVisionRoutingAndServer:
    """Tests Vision model configs, Groq/Ollama adapters, and /api/chat routing."""

    def _make_bare_router(self, active_providers: list[ProviderName]) -> ModelRouter:
        router = ModelRouter.__new__(ModelRouter)
        router._failed_auth_providers = set()
        router._providers = {p: (MagicMock() if p in active_providers else None) for p in ProviderName}
        return router

    def test_vision_model_flags_and_candidate_priority(self):
        assert MODELS["groq-vision"].supports_vision is True
        assert MODELS["groq-vision"].supports_images is False
        assert MODELS["gemini-pro"].supports_vision is True
        assert MODELS["gemini-pro"].supports_images is False
        assert MODELS["gemini-imagen"].supports_images is True

        router = self._make_bare_router([ProviderName.GEMINI, ProviderName.GROQ, ProviderName.OLLAMA])
        cls = ClassificationResult(task_type=TaskType.GENERAL, confidence=0.95, reasoning="Visual query")

        orig_keys = list(custom_keys_manager._keys)
        try:
            custom_keys_manager._keys = [
                CustomKeyEntry(id="k1", key="gsk-test", provider="groq", priority=1, is_active=True),
                CustomKeyEntry(id="k2", key="AIza-test", provider="gemini", priority=2, is_active=True),
            ]
            cands = router._resolve_candidates(cls, image_data=b"\x89PNG\r\n")
            model_ids = [c.model_id for c in cands]
            # Gemini remains first when online, Groq Scout Vision second, local Ollama fallback last
            assert cands[0].provider == ProviderName.GEMINI
            assert MODELS["groq-vision"].model_id in model_ids
            assert cands[-1].provider == ProviderName.OLLAMA

            # Explicit @groq override with image uses Groq Vision directly
            forced_groq = ClassificationResult(
                task_type=TaskType.GENERAL,
                confidence=1.0,
                reasoning="Forced @groq",
                was_forced=True,
                provider_override="groq",
            )
            groq_cands = router._resolve_candidates(forced_groq, image_data=b"\x89PNG\r\n")
            assert len(groq_cands) == 1
            assert groq_cands[0].model_id == MODELS["groq-vision"].model_id

            # Explicit P1 Ollama puts local-llama first
            custom_keys_manager._keys.insert(
                0,
                CustomKeyEntry(id="k0", key="http://localhost:11434", provider="ollama", priority=1, is_active=True),
            )
            ollama_first = router._resolve_candidates(cls, image_data=b"\x89PNG\r\n")
            assert ollama_first[0].provider == ProviderName.OLLAMA
        finally:
            custom_keys_manager._keys = orig_keys

    def test_groq_and_ollama_vision_payload_formatting(self):
        from orchestra.providers.groq_provider import GroqProvider
        from orchestra.providers.ollama_provider import OllamaProvider

        img_bytes = _make_sample_png_bytes()
        expected_b64 = base64.b64encode(img_bytes).decode("ascii")

        # 1. Groq OpenAI-compatible multimodal message format
        groq_prov = GroqProvider(api_key="gsk-unit-test")
        mock_msg = MagicMock(content="I see a green square.")
        mock_choice = MagicMock(message=mock_msg, finish_reason="stop")
        mock_resp = MagicMock(choices=[mock_choice], usage=MagicMock(prompt_tokens=10, completion_tokens=5))
        groq_prov._client = MagicMock()
        groq_prov._client.chat.completions.create.return_value = mock_resp

        res_groq = groq_prov.generate_text(
            prompt="What shape is this?",
            model_id=MODELS["groq-vision"].model_id,
            image_data=img_bytes,
        )
        assert "green square" in res_groq.content
        sent_messages = groq_prov._client.chat.completions.create.call_args.kwargs["messages"]
        user_msg = sent_messages[-1]
        assert isinstance(user_msg["content"], list)
        assert user_msg["content"][0] == {"type": "text", "text": "What shape is this?"}
        assert user_msg["content"][1]["image_url"]["url"] == f"data:image/png;base64,{expected_b64}"

        # 2. Ollama /api/chat images payload
        ollama_prov = OllamaProvider()
        mock_http_resp = MagicMock()
        mock_http_resp.status_code = 200
        mock_http_resp.json.return_value = {
            "message": {"content": "A green square."},
            "prompt_eval_count": 12,
            "eval_count": 4,
        }
        with patch("orchestra.providers.ollama_provider.requests.post", return_value=mock_http_resp) as mock_post:
            res_ollama = ollama_prov.generate_text(
                prompt="Describe image",
                model_id="llama3.2-vision",
                image_data=img_bytes,
            )
            assert res_ollama.content == "A green square."
            posted_json = mock_post.call_args.kwargs["json"]
            assert posted_json["messages"][-1]["images"] == [expected_b64]

    def test_server_attached_image_avoids_classifier_hijack(self, tmp_path: Path):
        import orchestra.server as srv

        orig_mem, orig_prof, orig_route = srv.memory, srv.profile_memory, srv.router
        orig_char_db = srv.character_registry._db

        db = MemoryDatabase(tmp_path / "vision_server.db")
        srv.character_registry.attach_db(db)
        srv.memory = SessionMemory()
        srv.memory.db = db
        srv.profile_memory = UserProfileMemory(db=db)

        mock_router = MagicMock(spec=ModelRouter)
        mock_router.route_text.return_value = (
            GenerationResult(
                content="This button opens the deploy settings.",
                model_used=MODELS["gemini-pro"].display_name,
                provider="gemini",
                latency_ms=80.0,
            ),
            RoutingDecision(
                task_type=TaskType.GENERAL,
                primary_model=MODELS["gemini-pro"].display_name,
                primary_provider="gemini",
                fallback_model=MODELS["groq-vision"].display_name,
                fallback_provider="groq",
                model_actually_used=MODELS["gemini-pro"].display_name,
                provider_actually_used="gemini",
                classification_confidence=1.0,
                classification_reasoning="Visual query",
                used_fallback=False,
            ),
        )
        srv.router = mock_router

        try:
            b64 = base64.b64encode(_make_sample_png_bytes()).decode("ascii")
            # Prompt phrased like "explain what's on my screen" must NOT get hijacked into text-only screen_glance
            with patch.object(srv.classifier, "classify") as mock_classify:
                res = srv.chat(
                    srv.ChatRequest(
                        prompt="Look at my screen selection and explain this error",
                        image_base64=b64,
                    )
                )
            mock_classify.assert_not_called()
            assert res.success is True
            assert res.task_type == TaskType.GENERAL.value
            call_kwargs = mock_router.route_text.call_args.kwargs
            assert isinstance(call_kwargs["image_data"], bytes)
            assert "[Visual Context Attached]" in call_kwargs["system_prompt"]
        finally:
            srv.memory = orig_mem
            srv.profile_memory = orig_prof
            srv.router = orig_route
            srv.character_registry.attach_db(orig_char_db)


class TestHoldToTalkAndGlobalHotkeys:
    """Tests Push-to-Talk STTEngine, LiveVoiceSession, and Win32 hotkeys."""

    def test_stt_ptt_mode_bypasses_calibration_and_handles_empty(self):
        import orchestra.voice.stt_engine as stt_mod

        class FakeInputStream:
            def __init__(self, samplerate, channels, dtype, blocksize, callback):
                self.blocksize = blocksize
                self.callback = callback

            def __enter__(self):
                # Feed ~0.35s of non-silent audio blocks at t=0
                sample = np.full((self.blocksize, 1), 0.12, dtype=np.float32)
                for _ in range(4):
                    self.callback(sample, self.blocksize, None, None)
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

        fake_sd = MagicMock()
        fake_sd.InputStream = FakeInputStream

        transcripts = []
        with patch.object(stt_mod, "_ensure_imports", return_value=True), \
             patch.object(stt_mod, "_sounddevice", fake_sd):
            stt = stt_mod.STTEngine(on_transcript=transcripts.append)
            with patch.object(stt, "_transcribe_buffer", return_value=True) as mock_transcribe:
                stt.start(ptt_mode=True)
                assert stt._calibrating is False
                time.sleep(0.15)
                stt.stop_ptt()
                if stt._thread:
                    stt._thread.join(timeout=2.0)
                assert mock_transcribe.call_count == 1
                assert stt._running is False

        # Empty / silent PTT release triggers on_empty callback
        class SilentInputStream:
            def __init__(self, *args, **kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

        fake_sd_silent = MagicMock()
        fake_sd_silent.InputStream = SilentInputStream
        empty_hits = []
        with patch.object(stt_mod, "_ensure_imports", return_value=True), \
             patch.object(stt_mod, "_sounddevice", fake_sd_silent):
            stt_empty = stt_mod.STTEngine()
            stt_empty.start(ptt_mode=True)
            time.sleep(0.05)
            stt_empty.stop_ptt(on_empty=lambda: empty_hits.append(True))
            if stt_empty._thread:
                stt_empty._thread.join(timeout=2.0)
            assert empty_hits == [True]
            assert stt_empty._running is False

    def test_live_session_ptt_bypasses_wake_word_and_recovers_idle(self):
        from orchestra.voice.live_session import LiveVoiceSession, VoiceState

        commands_received = []
        states_seen = []
        done_evt = threading.Event()

        def _on_cmd(text: str) -> str:
            commands_received.append(text)
            done_evt.set()
            return ""  # Qt widget flow returns "" and handles chat async

        session = LiveVoiceSession(on_command=_on_cmd, on_state_change=states_seen.append)
        session.stt = MagicMock()
        session.stt._running = False
        session.tts = MagicMock()
        session.tts.is_speaking = False

        # Ambient non-wake speech while NOT in PTT is ignored
        session._handle_transcript("hello world without wake phrase")
        assert commands_received == []

        # Hold-to-Talk arms direct command bypass
        session.start_push_to_talk()
        assert session.state == VoiceState.LISTENING
        assert session._ptt_pending_transcript is True
        session.stt.start.assert_called_once_with(ptt_mode=True)

        # Simulate user releasing PTT and STT delivering transcript without wake word
        session.stop_push_to_talk()
        session.stt.stop_ptt.assert_called_once()
        session._handle_transcript("summarize my open terminal errors")
        assert done_evt.wait(timeout=2.0)
        time.sleep(0.05)

        assert commands_received == ["summarize my open terminal errors"]
        assert session._ptt_pending_transcript is False
        assert session.state == VoiceState.IDLE

        # If PTT released with empty audio, _on_ptt_empty resets state to IDLE cleanly and triggers on_ptt_empty
        empty_cb_hits = []
        session.on_ptt_empty = lambda: empty_cb_hits.append(True)
        session._ptt_active = True
        session._ptt_pending_transcript = True
        session._set_state(VoiceState.LISTENING)
        session._ptt_active = False
        session._on_ptt_empty()
        assert session.state == VoiceState.IDLE
        assert empty_cb_hits == [True]

        # Speaking end: when STT is NOT running (PTT mode), TTS finishes back to IDLE (not stuck LISTENING)
        assert session.tts  # verify mock replaced after real wiring check
        real_sess = LiveVoiceSession(on_command=_on_cmd, on_state_change=states_seen.append)
        assert real_sess.tts.on_speaking_end == real_sess._on_speaking_finished
        real_sess.stt = MagicMock()
        real_sess.stt._running = False
        real_sess._set_state(VoiceState.SPEAKING)
        real_sess._on_speaking_finished()
        assert real_sess.state == VoiceState.IDLE

        # When STT IS running (Wake-word active mode), TTS finishes into multi-turn LISTENING window
        real_sess.stt._running = True
        real_sess._set_state(VoiceState.SPEAKING)
        real_sess._on_speaking_finished()
        assert real_sess.state == VoiceState.LISTENING
        real_sess.stop()
        session.stop()

    def test_native_hotkey_filter_jarvis_bindings_and_legacy_removed(self):
        import ctypes.wintypes as wt
        from PyQt6.QtCore import QAbstractNativeEventFilter
        import orchestra.hotkey_listener as hk_mod

        for legacy in ("HOTKEY_CIRCLE_ASK", "HOTKEY_ALT_SPACE", "HOTKEY_CTRL_0", "HOTKEY_CTRL_NUMPAD0", "HOTKEY_PTT"):
            assert not hasattr(hk_mod, legacy), f"Legacy hotkey constant should be removed: {legacy}"

        assert issubclass(hk_mod.NativeHotkeyFilter, QAbstractNativeEventFilter)

        registered_specs = []
        ptt_events = []
        toggle_hits = []
        chat_hits = []

        fake_user32 = MagicMock()

        def _reg(_hwnd, hk_id, mod, vk):
            registered_specs.append((hk_id, mod, vk))
            return 1

        fake_user32.RegisterHotKey.side_effect = _reg
        fake_user32.UnregisterHotKey.return_value = 1

        # Poll states for (VK_S, VK_MENU):
        # Poll 1: both held -> stays active
        # Poll 2: S held, Alt released -> immediately stops PTT (prevents stray 'sssss')
        key_polls = [0x8000, 0x8000, 0x8000, 0x0000]
        fake_user32.GetAsyncKeyState.side_effect = key_polls

        with patch.object(hk_mod, "user32", fake_user32):
            flt = hk_mod.NativeHotkeyFilter(
                on_ptt_press=lambda: ptt_events.append("press"),
                on_ptt_release=lambda: ptt_events.append("release"),
                on_toggle_robot=lambda: toggle_hits.append(True),
                on_full_chat=lambda: chat_hits.append(True),
            )
            failures = flt.start()
            assert failures == []
            expected_mod = hk_mod.MOD_ALT | hk_mod.MOD_NOREPEAT
            assert registered_specs == [
                (hk_mod.HOTKEY_PTT_ALT_S, expected_mod, hk_mod.VK_S),
                (hk_mod.HOTKEY_TOGGLE_ROBOT, expected_mod, hk_mod.VK_R),
                (hk_mod.HOTKEY_FULL_CHAT, expected_mod, hk_mod.VK_C),
            ]

            msg = wt.MSG()
            msg.message = hk_mod.WM_HOTKEY

            # Alt+R & Alt+C handled directly via Qt QAbstractNativeEventFilter.nativeEventFilter
            msg.wParam = hk_mod.HOTKEY_TOGGLE_ROBOT
            assert flt.nativeEventFilter(b"windows_generic_MSG", ctypes.addressof(msg)) == (True, 0)
            msg.wParam = hk_mod.HOTKEY_FULL_CHAT
            assert flt.nativeEventFilter(b"windows_generic_MSG", ctypes.addressof(msg)) == (True, 0)

            # Unrelated Windows message is ignored
            other = wt.MSG()
            other.message = 0x0100  # WM_KEYDOWN
            assert flt.nativeEventFilter(b"windows_generic_MSG", ctypes.addressof(other)) == (False, 0)

            # Alt+S starts PTT; releasing EITHER Alt or S ends hold cleanly
            msg.wParam = hk_mod.HOTKEY_PTT_ALT_S
            assert flt.nativeEventFilter(b"windows_generic_MSG", ctypes.addressof(msg)) == (True, 0)
            assert ptt_events == ["press"]
            assert flt.poll_ptt_release() is False
            assert flt.poll_ptt_release() is True
            assert ptt_events == ["press", "release"]

            # 30s watchdog safety cap stops held PTT even if keys still appear down
            fake_user32.GetAsyncKeyState.side_effect = [0x8000, 0x8000]
            flt._ptt_held = True
            flt._ptt_started_at = time.monotonic() - 35.0
            assert flt.poll_ptt_release() is True
            assert ptt_events == ["press", "release", "release"]

            flt.stop()
            assert fake_user32.UnregisterHotKey.call_count == 3

        # Simulate Win32 error 1409 (e.g. NVIDIA Overlay owns Alt+R)
        conflict_user32 = MagicMock()

        def _reg_with_conflict(_hwnd, hk_id, _mod, _vk):
            if hk_id == hk_mod.HOTKEY_TOGGLE_ROBOT:
                ctypes.set_last_error(hk_mod.ERROR_HOTKEY_ALREADY_REGISTERED)
                return 0
            ctypes.set_last_error(0)
            return 1

        conflict_user32.RegisterHotKey.side_effect = _reg_with_conflict
        conflict_user32.UnregisterHotKey.return_value = 1
        with patch.object(hk_mod, "user32", conflict_user32):
            flt2 = hk_mod.NativeHotkeyFilter()
            failed = flt2.start()
            assert len(failed) == 1
            assert failed[0]["label"] == "Alt+R"
            assert failed[0]["error_code"] == 1409
            assert "NVIDIA" in failed[0]["hint"]
            flt2.stop()


class TestDesktopUIAndWebParity:
    """Tests HoldToTalkButton, ChatBubblePopup, FloatingWidget & Web UI."""

    def test_hold_to_talk_button_hold_vs_quick_tap(self):
        _ensure_qapp()
        from orchestra.ui.chat_popup import HoldToTalkButton

        btn = HoldToTalkButton("🎤")
        btn.resize(32, 32)
        events = []
        btn.quick_clicked.connect(lambda: events.append("quick"))
        btn.hold_started.connect(lambda: events.append("hold_start"))
        btn.hold_released.connect(lambda: events.append("hold_release"))

        # Quick tap (< 220ms)
        press = QMouseEvent(
            QMouseEvent.Type.MouseButtonPress,
            QPointF(10, 10),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        release = QMouseEvent(
            QMouseEvent.Type.MouseButtonRelease,
            QPointF(10, 10),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        btn.mousePressEvent(press)
        btn.mouseReleaseEvent(release)
        assert events == ["quick"]

        # Hold (>= 220ms)
        events.clear()
        btn.mousePressEvent(press)
        btn._hold_timer.stop()
        btn._activate_hold()
        # Even if cursor slips slightly outside button before release, hold_released fires cleanly
        far_release = QMouseEvent(
            QMouseEvent.Type.MouseButtonRelease,
            QPointF(90, 90),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        btn.mouseReleaseEvent(far_release)
        assert events == ["hold_start", "hold_release"]
        btn.close()

    def test_chat_popup_and_widget_image_attach_flow_and_circle_ask_removed(self):
        _ensure_qapp()
        import orchestra.ui as ui_facade
        from orchestra.ui.chat_popup import ChatBubblePopup, qimage_to_png_base64
        from orchestra.ui.floating_widget import DarkiFloatingWidget
        from orchestra.ui.sse_client import BackendEventListener
        from PyQt6.QtGui import QImage

        assert not hasattr(ui_facade, "ScreenCaptureOverlay")
        assert not hasattr(ui_facade, "capture_virtual_screens")

        img = QImage(48, 36, QImage.Format.Format_RGBA8888)
        img.fill(QColor(34, 197, 94, 255))
        b64 = qimage_to_png_base64(img)
        assert base64.b64decode(b64).startswith(b"\x89PNG")

        with patch.object(ChatBubblePopup, "load_recent_history", lambda self: None):
            popup = ChatBubblePopup()
            assert hasattr(popup, "attach_btn")
            assert not hasattr(popup, "capture_btn")
            assert not hasattr(popup, "capture_screen_requested")

            popup.set_attached_image(b64, label="diagram.png")
            assert not popup.attachment_frame.isHidden()
            assert "diagram.png" in popup.att_info_label.text()
            assert "48×36" in popup.att_info_label.text()

            sent = []
            popup.send_payload.connect(lambda p, img_b64: sent.append((p, img_b64)))
            popup._send_quick_visual_prompt("Explain this chart")
            assert sent == [("Explain this chart", b64)]
            assert popup.attachment_frame.isHidden()
            popup.close()

        with patch.object(BackendEventListener, "start", lambda self: None), \
             patch.object(DarkiFloatingWidget, "_sync_characters_from_server", lambda self: None), \
             patch.object(DarkiFloatingWidget, "_speak_startup_greeting", lambda self: None), \
             patch.object(ChatBubblePopup, "load_recent_history", lambda self: None):
            w = DarkiFloatingWidget()
            assert not hasattr(w, "start_circle_and_ask")
            assert not hasattr(w, "_capture_overlay")
            w.chat_popup.set_attached_image(b64, label="diagram.png")
            assert w.chat_popup._pending_image_base64 == b64

            with patch.object(w, "_handle_chat") as mock_handle:
                w.submit_command("summarize the attached chart")
                mock_handle.assert_called_once_with("summarize the attached chart", image_base64=b64)
            assert w.chat_popup._pending_image_base64 is None
            w.robot._hover_timer.stop()
            w.robot._blink_timer.stop()
            w.cleanup()
            w.close()

    def test_web_ui_sse_named_listeners_image_attach_and_ptt(self):
        static_dir = Path(__file__).resolve().parent.parent / "orchestra" / "static"
        index_html = (static_dir / "index.html").read_text(encoding="utf-8")
        app_js = (static_dir / "app.js").read_text(encoding="utf-8")
        style_css = (static_dir / "style.css").read_text(encoding="utf-8")

        # Named SSE listeners required by RFC 8895 EventBus frames
        assert 'es.addEventListener("connected"' in app_js
        assert 'es.addEventListener("character_changed"' in app_js
        assert 'es.addEventListener("proactive_alert"' in app_js

        # Visual attachment & paste parity
        assert 'id="web-attachment-preview"' in index_html
        assert 'id="image-upload-input"' in index_html
        assert "image_base64" in app_js
        assert 'addEventListener("paste"' in app_js
        assert ".web-attachment-preview" in style_css

        # Hold-to-Talk parity
        assert "ptt-holding" in app_js
        assert "pttShouldAutoSubmit" in app_js
        assert ".mic-icon-btn.ptt-holding" in style_css

    def test_jarvis_stealth_ptt_robot_toggle_full_chat_autostart_and_summon(self):
        app = _ensure_qapp()
        assert app is not None
        import orchestra.darki_main as dm
        import orchestra.server as srv
        from orchestra.config import settings
        from orchestra.ui.chat_popup import ChatBubblePopup
        from orchestra.ui.floating_widget import DarkiFloatingWidget
        from orchestra.ui.sse_client import BackendEventListener

        # 1) Stealth Alt+S PTT when robot is hidden: listening HUD -> empty discard -> voice reply speaks + shows HUD
        with patch.object(BackendEventListener, "start", lambda self: None), \
             patch.object(DarkiFloatingWidget, "_sync_characters_from_server", lambda self: None), \
             patch.object(DarkiFloatingWidget, "_speak_startup_greeting", lambda self: None), \
             patch.object(ChatBubblePopup, "load_recent_history", lambda self: None):
            w = DarkiFloatingWidget(silent_start=True)
            spoken = []
            w.speak_requested.connect(spoken.append)
            orig_voice = settings.voice_enabled
            try:
                settings.voice_enabled = False
                w.hide()
                assert not w.isVisible()

                # Press Alt+S while hidden: compact listening callout displays inside screen geometry
                w.begin_external_ptt()
                assert w.speech_callout.isVisible()
                assert w.speech_callout._is_listening is True

                # Empty/tap release hides stealth callout & restores idle cleanly
                w.handle_ptt_empty()
                assert not w.speech_callout.isVisible()
                assert w.robot._state == "idle"

                # Voice command from Alt+S ALWAYS speaks aloud + renders in callout even when voice_enabled=False
                with patch("orchestra.ui.floating_widget.ChatWorker.start", lambda self: None):
                    w.submit_voice_command("what time is it")
                assert w.speech_callout.isVisible()
                assert w.speech_callout._is_thinking is True

                long_reply = "It is currently 3:00 AM. " + ("Here is detailed orbital context for your schedule. " * 9)
                w._on_chat_response({"content": long_reply, "options": []})
                assert w.speech_callout.isVisible()
                assert "3:00 AM" in w.speech_callout._full_text
                assert len(spoken) == 1
                assert "3:00 AM" in spoken[0]

                # 2) Alt+R toggles robot ONLY (chat_popup stays closed), second press hides robot & child bubbles cleanly
                w.hide()
                shown = w.toggle_visibility_on_cursor_monitor()
                assert shown is True
                assert w.isVisible()
                assert not w.chat_popup.isVisible()

                w.activate_popup()
                assert w.chat_popup.isVisible()
                hidden = w.toggle_visibility_on_cursor_monitor()
                assert hidden is False
                assert not w.isVisible()
                assert not w.chat_popup.isVisible()
                assert not w.speech_callout.isVisible()
            finally:
                settings.voice_enabled = orig_voice
                w.cleanup()
                w.close()

        # 3) Alt+C opens --chat-window once, then focuses existing window PID without spawning duplicate
        fake_proc = MagicMock()
        fake_proc.pid = 42424
        fake_proc.poll.return_value = None
        orig_proc = dm._full_chat_proc
        dm._full_chat_proc = None
        try:
            with patch.object(dm.subprocess, "Popen", return_value=fake_proc) as mock_popen, \
                 patch.object(dm, "_focus_window_by_pid", return_value=True) as mock_focus:
                dm._open_full_chat()
                assert mock_popen.call_count == 1
                mock_focus.assert_not_called()

                dm._open_full_chat()
                assert mock_popen.call_count == 1  # No duplicate window
                mock_focus.assert_called_once_with(42424)
        finally:
            dm._full_chat_proc = orig_proc

        # 4) Win32 Mutex guard & Windows Run Registry helpers (fully mocked offline)
        fake_k32 = MagicMock()
        fake_k32.CreateMutexW.return_value = 999
        fake_k32.last_error = 0
        ok, h = dm.acquire_single_instance_mutex(kernel32_dll=fake_k32)
        assert ok is True and h == 999

        fake_k32.last_error = dm.ERROR_ALREADY_EXISTS
        ok2, h2 = dm.acquire_single_instance_mutex(kernel32_dll=fake_k32)
        assert ok2 is False and h2 is None
        fake_k32.CloseHandle.assert_called_with(999)

        reg_store = {}

        class _FakeKey:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        fake_winreg = MagicMock()
        fake_winreg.HKEY_CURRENT_USER = 1
        fake_winreg.KEY_READ = 2
        fake_winreg.KEY_SET_VALUE = 4
        fake_winreg.REG_SZ = 1
        fake_winreg.CreateKey.side_effect = lambda *_a: _FakeKey()
        fake_winreg.OpenKey.side_effect = lambda *_a: _FakeKey()

        def _set_val(_k, name, _r, _t, val):
            reg_store[name] = val

        def _query_val(_k, name):
            if name not in reg_store:
                raise FileNotFoundError(name)
            return (reg_store[name], 1)

        def _del_val(_k, name):
            if name not in reg_store:
                raise FileNotFoundError(name)
            del reg_store[name]

        fake_winreg.SetValueEx.side_effect = _set_val
        fake_winreg.QueryValueEx.side_effect = _query_val
        fake_winreg.DeleteValue.side_effect = _del_val

        assert dm.is_autostart_enabled(reg_module=fake_winreg) is False
        assert dm.set_autostart_enabled(True, reg_module=fake_winreg) is True
        assert "--background" in reg_store[dm.RUN_VALUE_NAME]
        assert dm.is_autostart_enabled(reg_module=fake_winreg) is True
        assert dm.set_autostart_enabled(False, reg_module=fake_winreg) is True
        assert dm.is_autostart_enabled(reg_module=fake_winreg) is False

        # 5) /api/desktop/summon route registered before '/' static catch-all & emits ui_action
        route_paths = [getattr(r, "path", None) for r in srv.app.routes]
        assert route_paths.index("/api/desktop/summon") < route_paths.index("/")
        sub_q = srv.event_bus.subscribe()
        try:
            res = srv.api_desktop_summon(srv.DesktopSummonRequest(action="summon_robot"))
            assert res == {"success": True, "action": "summon_robot"}
            ev = sub_q.get_nowait()
            assert ev["type"] == "ui_action"
            assert ev["data"] == {"action": "summon_robot"}
        finally:
            srv.event_bus.unsubscribe(sub_q)
