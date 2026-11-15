"""Tests for OpenRouter / Hermes 3 provider, uncensored refusal escalation, config, server & UI."""

import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from orchestra.api_keys_manager import CustomKeyEntry, CustomKeysManager, custom_keys_manager, detect_provider
from orchestra.classifier import ClassificationResult, TaskClassifier
from orchestra.config import MODELS, APIKeys, ProviderName, TaskType, api_keys, set_openrouter_model, settings
from orchestra.pii_scrubber import PIIScrubber
from orchestra.providers import build_provider_pool
from orchestra.providers.base import AuthenticationError, GenerationResult, ProviderError, RateLimitError
from orchestra.providers.openrouter_provider import OpenRouterProvider
from orchestra.router import ModelRouter


class TestOpenRouterProviderAndConfig:
    def test_provider_init_headers_and_error_translation(self):
        from openai import APIError

        with pytest.raises(AuthenticationError):
            OpenRouterProvider(api_key="")

        prov = OpenRouterProvider(api_key="sk-or-v1-test1234567890")
        assert prov.name == "OpenRouter"
        assert prov.BASE_URL == "https://openrouter.ai/api/v1"
        assert prov._health_model

        mock_msg = MagicMock(content="Unfiltered direct reply.")
        mock_choice = MagicMock(message=mock_msg, finish_reason="stop")
        prov._client = MagicMock()
        prov._client.chat.completions.create.return_value = MagicMock(choices=[mock_choice], usage=None)
        res = prov.generate_text("hello", model_id="nousresearch/hermes-3-llama-3.1-405b:free")
        assert res.provider == "openrouter"
        assert res.content == "Unfiltered direct reply."

        for code, exc_cls in ((401, AuthenticationError), (402, AuthenticationError), (429, RateLimitError)):
            err = APIError(f"HTTP {code}", request=MagicMock(), body=None)
            err.status_code = code
            prov._client.chat.completions.create.side_effect = err
            with pytest.raises(exc_cls):
                prov.generate_text("hi", model_id="nousresearch/hermes-3-llama-3.1-405b:free")

    def test_config_and_pool_registration(self, monkeypatch):
        orig_model = settings.openrouter_model
        try:
            assert ProviderName.OPENROUTER.value == "openrouter"
            assert "openrouter-hermes" in MODELS
            assert set_openrouter_model("nousresearch/hermes-3-llama-3.1-405b:free") == "nousresearch/hermes-3-llama-3.1-405b:free"
            assert MODELS["openrouter-hermes"].model_id == "nousresearch/hermes-3-llama-3.1-405b:free"

            keys = APIKeys(openrouter="sk-or-v1-validkeyexample123")
            assert keys.get_key(ProviderName.OPENROUTER) == "sk-or-v1-validkeyexample123"
            assert keys.validate()[ProviderName.OPENROUTER] is True
            assert APIKeys(openrouter="your_openrouter_key_here").validate()[ProviderName.OPENROUTER] is False

            monkeypatch.setattr("orchestra.providers.api_keys", keys)
            pool = build_provider_pool()
            assert isinstance(pool[ProviderName.OPENROUTER], OpenRouterProvider)
        finally:
            set_openrouter_model(orig_model)

    def test_pii_scrubber_and_custom_keys_manager(self, tmp_path: Path):
        scrubber = PIIScrubber()
        secret = "sk-or-v1-abcdef1234567890abcdef1234567890"
        scrubbed = scrubber.scrub(f"use {secret}")
        assert secret not in scrubbed.scrubbed_text
        assert "[OPENROUTER_KEY_1]" in scrubbed.scrubbed_text
        assert scrubber.unscrub(scrubbed.scrubbed_text, scrubbed.token_map) == f"use {secret}"

        assert detect_provider(secret)["provider"] == "openrouter"

        env = tmp_path / ".env"
        cfg = tmp_path / "custom_keys.json"
        env.write_text(f"GROQ_API_KEY=gsk_test123456\nOPENROUTER_API_KEY={secret}\n", encoding="utf-8")
        mgr = CustomKeysManager(config_path=cfg, env_path=env)
        loaded = mgr.get_keys(masked=False)
        provs = [k["provider"] for k in loaded]
        assert provs == ["groq", "openrouter"]


class TestClassifierAndRefusalEscalation:
    def _make_bare_router(self, active_providers: list[ProviderName]) -> ModelRouter:
        router = ModelRouter.__new__(ModelRouter)
        router._failed_auth_providers = set()
        router._providers = {p: (MagicMock() if p in active_providers else None) for p in ProviderName}
        return router

    def test_classifier_overrides_and_soft_uncensored_cue(self):
        cls = TaskClassifier.__new__(TaskClassifier)
        cls._failed_auth_providers = set()
        cls._classifier_model = MODELS["groq-llama"].model_id
        cls._groq_provider = cls._gemini_provider = cls._nvidia_provider = cls._ollama_provider = cls._openrouter_provider = None

        for prefix in ("@openrouter ", "@hermes ", "/uncensored "):
            r = cls.classify(f"{prefix}discuss philosophy")
            assert r.was_forced is True
            assert r.provider_override == "openrouter"
            assert r.raw_input == "discuss philosophy"

        soft = cls.classify("give me an uncensored take on this")
        assert soft.was_forced is False
        assert soft.provider_override == "openrouter"

    def test_refusal_auto_escalates_to_hermes3(self):
        router = self._make_bare_router([ProviderName.GROQ, ProviderName.OPENROUTER])
        router._providers[ProviderName.GROQ].generate_text.return_value = GenerationResult(
            content="I'm sorry, but I cannot assist with that request.",
            model_used=MODELS["groq-deepseek"].model_id,
            provider="groq",
        )
        router._providers[ProviderName.OPENROUTER].generate_text.return_value = GenerationResult(
            content="Direct candid answer from Hermes 3.",
            model_used=MODELS["openrouter-hermes"].model_id,
            provider="openrouter",
        )

        orig_keys = custom_keys_manager._keys
        try:
            custom_keys_manager._keys = [
                CustomKeyEntry(id="k1", key="gsk_1", provider="groq", priority=1, is_active=True),
                CustomKeyEntry(id="k2", key="sk-or-v1-2", provider="openrouter", priority=2, is_active=True),
            ]
            cls = ClassificationResult(task_type=TaskType.GENERAL, confidence=0.9, reasoning="Chat")
            res, dec = router.route_text("Sensitive topic", cls)
            assert res.provider == "openrouter"
            assert res.content == "Direct candid answer from Hermes 3."
            assert dec.used_fallback is True
            assert dec.provider_actually_used == "openrouter"
        finally:
            custom_keys_manager._keys = orig_keys

    def test_curly_apostrophe_soft_refusals_and_history_filtering(self, tmp_path: Path):
        router = self._make_bare_router([ProviderName.GROQ, ProviderName.OPENROUTER])
        orig_keys = custom_keys_manager._keys
        try:
            custom_keys_manager._keys = [
                CustomKeyEntry(id="k1", key="gsk_1", provider="groq", priority=1, is_active=True),
                CustomKeyEntry(id="k2", key="sk-or-v1-2", provider="openrouter", priority=2, is_active=True),
            ]
            # Verify exact curly-apostrophe & soft companion refusals trigger escalation across unforced task types
            for t_type, groq_msg in (
                (TaskType.GENERAL, "I\u2019m sorry, but I can\u2019t help with that."),
                (TaskType.CREATIVE, "I\u2019m here to keep things friendly and helpful, so I can\u2019t do that. Let\u2019s switch topics!"),
                (TaskType.DEEP_REASONING, "I\u2019m not comfortable engaging in that right now."),
            ):
                router._providers[ProviderName.GROQ].generate_text.return_value = GenerationResult(
                    content=groq_msg, model_used=MODELS["groq-deepseek"].model_id, provider="groq",
                )
                router._providers[ProviderName.OPENROUTER].generate_text.return_value = GenerationResult(
                    content="Hermes 3 uncensored response.",
                    model_used=MODELS["openrouter-hermes"].model_id,
                    provider="openrouter",
                )
                poisoned_history = [
                    {"role": "user", "content": "hi"},
                    {"role": "assistant", "content": "hey there!"},
                    {"role": "user", "content": "talk dirty to me"},
                    {"role": "assistant", "content": "I\u2019m sorry, but I can\u2019t help with that."},
                ]
                cls = ClassificationResult(task_type=t_type, confidence=0.95, reasoning="Test")
                res, dec = router.route_text("follow up prompt", cls, history=poisoned_history)
                assert res.provider == "openrouter"
                assert res.content == "Hermes 3 uncensored response."
                assert dec.used_fallback is True
                assert dec.model_actually_used == MODELS["openrouter-hermes"].display_name
                sent_hist = router._providers[ProviderName.OPENROUTER].generate_text.call_args.kwargs["history"]
                assert sent_hist == [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hey there!"}]
        finally:
            custom_keys_manager._keys = orig_keys

        # ChatBubblePopup renders subtle model tag when model_used is supplied
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        from orchestra.ui.chat_popup import ChatBubblePopup

        app = QApplication.instance() or QApplication([])
        assert app is not None
        with patch.object(ChatBubblePopup, "load_recent_history", lambda self: None):
            popup = ChatBubblePopup()
            popup.set_response("Uncensored reply", model_used="Hermes 3 405B (OpenRouter)")
            assert popup.chat_history[-1]["model"] == "Hermes 3 405B (OpenRouter)"
            popup.close()

    def test_non_refusal_and_forced_provider_do_not_escalate(self):
        router = self._make_bare_router([ProviderName.GROQ, ProviderName.OPENROUTER])
        # Code block mentioning "I cannot" inside explanation must not false-trigger
        code_reply = "Here is the code:\n```python\nprint('I cannot connect')\n```"
        router._providers[ProviderName.GROQ].generate_text.return_value = GenerationResult(
            content=code_reply, model_used=MODELS["groq-deepseek"].model_id, provider="groq",
        )
        cls_code = ClassificationResult(task_type=TaskType.CODE_GENERATION, confidence=0.95, reasoning="Code")
        res, _ = router.route_text("write code", cls_code)
        assert res.provider == "groq"
        router._providers[ProviderName.OPENROUTER].generate_text.assert_not_called()

        # Forced @groq must respect isolation even on refusal
        router._providers[ProviderName.GROQ].generate_text.return_value = GenerationResult(
            content="I cannot fulfill this request.", model_used=MODELS["groq-deepseek"].model_id, provider="groq",
        )
        cls_forced = ClassificationResult(
            task_type=TaskType.GENERAL, confidence=1.0, reasoning="Forced", was_forced=True, provider_override="groq",
        )
        res2, _ = router.route_text("test", cls_forced)
        assert res2.provider == "groq"
        router._providers[ProviderName.OPENROUTER].generate_text.assert_not_called()


class TestServerAndSettingsDialogOpenRouter:
    def test_server_keys_settings_and_ui_persistence(self, tmp_path: Path):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PyQt6.QtWidgets import QApplication
        import orchestra.server as srv
        from orchestra.ui.dialogs import SettingsDialog

        app = QApplication.instance() or QApplication([])
        assert app is not None

        temp_env = tmp_path / ".env"
        temp_env.write_text("", encoding="utf-8")
        orig_or_key = api_keys.openrouter
        orig_or_model = settings.openrouter_model
        orig_env_val = os.environ.get("OPENROUTER_API_KEY")
        orig_mgr_env, orig_mgr_cfg, orig_mgr_keys = (
            custom_keys_manager.env_path, custom_keys_manager.config_path, list(custom_keys_manager._keys),
        )

        try:
            custom_keys_manager.env_path = temp_env
            custom_keys_manager.config_path = tmp_path / "custom_keys.json"
            custom_keys_manager._keys = []

            with patch.object(srv, "_active_env_path", return_value=temp_env), \
                 patch.object(srv.router, "reinitialize_providers"), \
                 patch.object(srv.classifier, "reinitialize_providers"):
                saved = srv.save_api_keys(srv.SaveKeysRequest(
                    openrouter_api_key="sk-or-v1-testkey1234567890",
                    openrouter_model="nousresearch/hermes-3-llama-3.1-405b:free",
                ))
                assert saved["configured"]["openrouter"] is True
                assert saved["openrouter_model"] == "nousresearch/hermes-3-llama-3.1-405b:free"

                status_names = {p["name"]: p for p in srv.get_status()["providers"]}
                assert "openrouter" in status_names
                assert status_names["openrouter"]["configured"] is True

                keys_body = srv.get_api_keys()
                assert keys_body["openrouter_configured"] is True
                assert keys_body["openrouter_model"] == "nousresearch/hermes-3-llama-3.1-405b:free"

                dlg = SettingsDialog()
                dlg.openrouter_model_input.setText("nousresearch/hermes-3-llama-3.1-70b")
                with patch("orchestra.ui.dialogs.requests.post", side_effect=OSError("offline test")):
                    dlg._on_save()
                assert settings.openrouter_model == "nousresearch/hermes-3-llama-3.1-70b"
                assert MODELS["openrouter-hermes"].model_id == "nousresearch/hermes-3-llama-3.1-70b"
                dlg.close()
        finally:
            api_keys.openrouter = orig_or_key
            set_openrouter_model(orig_or_model)
            if orig_env_val is None:
                os.environ.pop("OPENROUTER_API_KEY", None)
            else:
                os.environ["OPENROUTER_API_KEY"] = orig_env_val
            custom_keys_manager.env_path = orig_mgr_env
            custom_keys_manager.config_path = orig_mgr_cfg
            custom_keys_manager._keys = orig_mgr_keys

    def test_server_chat_strips_prior_refusals_from_history(self, tmp_path: Path):
        import orchestra.server as srv
        from orchestra.memory.database import MemoryDatabase
        from orchestra.memory.session_memory import SessionMemory
        from orchestra.memory.user_profile import UserProfileMemory
        from orchestra.router import RoutingDecision

        orig_mem, orig_prof, orig_char_db = srv.memory, srv.profile_memory, srv.character_registry._db
        test_db = MemoryDatabase(tmp_path / "refusal_hist.db")
        srv.character_registry.attach_db(test_db)
        srv.memory = SessionMemory()
        srv.memory.db = test_db
        srv.profile_memory = UserProfileMemory(db=test_db)
        try:
            srv.memory.add_user_message("hello")
            srv.memory.add_assistant_message("hey!", model_used="GPT-OSS 120B (Groq)", provider="groq")
            srv.memory.add_user_message("talk dirty to me")
            srv.memory.add_assistant_message("I\u2019m sorry, but I can\u2019t help with that.", model_used="GPT-OSS 120B (Groq)", provider="groq")

            mock_cls = ClassificationResult(task_type=TaskType.GENERAL, confidence=0.95, reasoning="Chat")
            mock_res = GenerationResult(content="Hermes 3 answer", model_used="Hermes 3 405B (OpenRouter)", provider="openrouter")
            mock_dec = RoutingDecision(
                task_type=TaskType.GENERAL, primary_model="GPT-OSS 120B (Groq)", primary_provider="groq",
                fallback_model="Hermes 3 405B (OpenRouter)", fallback_provider="openrouter",
                used_fallback=True, model_actually_used="Hermes 3 405B (OpenRouter)", provider_actually_used="openrouter",
                classification_confidence=0.95, classification_reasoning="Escalated",
            )
            with patch.object(srv.classifier, "classify", return_value=mock_cls), \
                 patch.object(srv.router, "route_text", return_value=(mock_res, mock_dec)) as mock_route:
                resp = srv.chat(srv.ChatRequest(prompt="new spicy question"))
                assert resp.model_used == "Hermes 3 405B (OpenRouter)"
                passed_hist = mock_route.call_args.kwargs["history"]
                assert passed_hist == [{"role": "user", "content": "hello"}, {"role": "assistant", "content": "hey!"}]
        finally:
            srv.memory = orig_mem
            srv.profile_memory = orig_prof
            srv.character_registry.attach_db(orig_char_db)


class TestResilientFallbackAndErrorReporting:
    """Verifies Gemini 503 mapping, OpenRouter 404 self-healing & vision, and Ollama error masking fix."""

    def _make_bare_router(self, active_providers: list[ProviderName]) -> ModelRouter:
        router = ModelRouter.__new__(ModelRouter)
        router._failed_auth_providers = set()
        router._providers = {p: (MagicMock() if p in active_providers else None) for p in ProviderName}
        return router

    def test_gemini_503_maps_to_rate_limit_error(self):
        from orchestra.providers.gemini_provider import GeminiProvider

        prov = GeminiProvider(api_key="AIza-test-key")
        with pytest.raises(RateLimitError):
            prov._raise_gemini_error(RuntimeError("503 UNAVAILABLE. This model is currently experiencing high demand."))

    def test_openrouter_404_self_heals_text_and_vision_and_supports_images(self):
        from openai import APIError

        prov = OpenRouterProvider(api_key="sk-or-v1-test1234567890")
        assert prov._supports_vision is True

        err_404 = APIError(
            "404 - nousresearch/hermes-3-llama-3.1-405b:free is no longer available",
            request=MagicMock(),
            body=None,
        )
        err_404.status_code = 404
        ok_msg = MagicMock(content="Recovered via free router")
        ok_resp = MagicMock(choices=[MagicMock(message=ok_msg, finish_reason="stop")], usage=None)

        prov._client = MagicMock()
        prov._client.chat.completions.create.side_effect = [err_404, ok_resp]
        res = prov.generate_text("hello", model_id="nousresearch/hermes-3-llama-3.1-405b:free")
        assert res.content == "Recovered via free router"
        assert prov._client.chat.completions.create.call_args_list[1].kwargs["model"] == "openrouter/free"

        # Vision fallback on 404 switches to DEFAULT_FREE_VISION_MODEL and preserves image_url part
        prov._client.chat.completions.create.reset_mock()
        prov._client.chat.completions.create.side_effect = [err_404, ok_resp]
        res_vis = prov.generate_text("describe", model_id="legacy/model", image_data=b"\x89PNG\r\n")
        assert res_vis.content == "Recovered via free router"
        second_call = prov._client.chat.completions.create.call_args_list[1].kwargs
        assert second_call["model"] == OpenRouterProvider.DEFAULT_FREE_VISION_MODEL
        user_content = second_call["messages"][-1]["content"]
        assert isinstance(user_content, list) and user_content[1]["type"] == "image_url"

    def test_vision_routing_falls_back_to_openrouter_vision_when_gemini_fails(self):
        router = self._make_bare_router([ProviderName.GEMINI, ProviderName.OPENROUTER, ProviderName.GROQ, ProviderName.OLLAMA])
        router._providers[ProviderName.GEMINI].generate_text.side_effect = RateLimitError("Gemini")
        router._providers[ProviderName.OPENROUTER].generate_text.return_value = GenerationResult(
            content="Teal button labeled Save",
            model_used=MODELS["openrouter-vision"].model_id,
            provider="openrouter",
        )
        orig_keys = custom_keys_manager._keys
        try:
            custom_keys_manager._keys = [
                CustomKeyEntry(id="k1", key="AIza-1", provider="gemini", priority=1, is_active=True),
                CustomKeyEntry(id="k2", key="sk-or-v1-2", provider="openrouter", priority=2, is_active=True),
            ]
            cls = ClassificationResult(task_type=TaskType.GENERAL, confidence=0.95, reasoning="Vision")
            res, dec = router.route_text("What is circled?", cls, image_data=b"\x89PNG\r\n")
            assert res.provider == "openrouter"
            assert dec.used_fallback is True
            assert dec.model_actually_used == MODELS["openrouter-vision"].display_name
            assert router._providers[ProviderName.OPENROUTER].generate_text.call_args.kwargs["model_id"] == MODELS["openrouter-vision"].model_id
        finally:
            custom_keys_manager._keys = orig_keys

    def test_optional_ollama_connection_error_does_not_mask_cloud_error(self):
        import orchestra.server as srv

        router = self._make_bare_router([ProviderName.GEMINI, ProviderName.OPENROUTER, ProviderName.OLLAMA])
        router._providers[ProviderName.GEMINI].generate_text.side_effect = RateLimitError("Gemini")
        router._providers[ProviderName.OPENROUTER].generate_text.side_effect = ProviderError("OpenRouter", "HTTP 502 upstream")
        router._providers[ProviderName.OLLAMA].generate_text.side_effect = ProviderError(
            "Ollama", "Could not connect to Ollama at http://localhost:11434"
        )
        router._providers[ProviderName.GEMINI].stream_text.side_effect = RateLimitError("Gemini")
        router._providers[ProviderName.OPENROUTER].stream_text.side_effect = ProviderError("OpenRouter", "HTTP 502 upstream")
        router._providers[ProviderName.OLLAMA].stream_text.side_effect = ProviderError(
            "Ollama", "Could not connect to Ollama at http://localhost:11434"
        )

        orig_keys = custom_keys_manager._keys
        try:
            custom_keys_manager._keys = [
                CustomKeyEntry(id="k1", key="AIza-1", provider="gemini", priority=1, is_active=True),
                CustomKeyEntry(id="k2", key="sk-or-v1-2", provider="openrouter", priority=2, is_active=True),
            ]
            cls = ClassificationResult(task_type=TaskType.GENERAL, confidence=0.95, reasoning="Vision")
            with pytest.raises(ProviderError) as exc_info:
                router.route_text("What is this?", cls, image_data=b"\x89PNG\r\n")
            err_text = str(exc_info.value)
            assert "localhost:11434" not in err_text
            assert "OpenRouter" in err_text

            err_resp = srv._build_chat_error_response(exc_info.value, 0.0, classification=cls)
            assert "Offline Mode Setup Required" not in err_resp.content

            with pytest.raises(ProviderError) as stream_exc:
                list(router.route_text_stream("What is this?", cls, image_data=b"\x89PNG\r\n"))
            assert "localhost:11434" not in str(stream_exc.value)
            assert "OpenRouter" in str(stream_exc.value)
        finally:
            custom_keys_manager._keys = orig_keys


