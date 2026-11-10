"""
OrchestraAI — Intelligence, Temporal Awareness & Priority Routing Tests
======================================================================
Verifies:
1. Priority-aware ModelRouter selection & auth-failure circuit breaking.
2. Vision-first routing & strict @ollama/@provider isolation without mutating ROUTING_TABLE.
3. NvidiaProvider 401/403 AuthenticationError mapping & <think> stripping.
4. Groq-first TaskClassifier ordering with valid Gemini fallback model ID.
5. GeminiProvider health_check using current non-retired flash model ID.
6. Live temporal awareness injection & enriched context preservation past PII scrubber.
"""

from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest

from orchestra.api_keys_manager import CustomKeyEntry, custom_keys_manager
from orchestra.classifier import ClassificationResult, TaskClassifier
from orchestra.config import MODELS, ROUTING_TABLE, ProviderName, TaskType
from orchestra.memory.database import MemoryDatabase
from orchestra.memory.session_memory import SessionMemory
from orchestra.memory.user_profile import UserProfileMemory
from orchestra.providers.base import AuthenticationError, GenerationResult, ProviderError
from orchestra.providers.gemini_provider import GeminiProvider
from orchestra.providers.nvidia_provider import NvidiaProvider
from orchestra.router import ModelRouter


class TestPriorityAndAuthRouting:
    """Tests for priority-ordered routing, high-IQ selection, and auth circuit-breaking."""

    def _make_bare_router(self, active_providers: list[ProviderName]) -> ModelRouter:
        router = ModelRouter.__new__(ModelRouter)
        router._failed_auth_providers = set()
        router._providers = {p: (MagicMock() if p in active_providers else None) for p in ProviderName}
        return router

    def test_respects_custom_keys_priority_order(self):
        router = self._make_bare_router([ProviderName.GROQ, ProviderName.GEMINI, ProviderName.OLLAMA])
        original_keys = custom_keys_manager._keys
        try:
            custom_keys_manager._keys = [
                CustomKeyEntry(id="k1", key="AIza_fake_1", provider="gemini", priority=1, is_active=True),
                CustomKeyEntry(id="k2", key="gsk_fake_2", provider="groq", priority=2, is_active=True),
            ]
            cls = ClassificationResult(task_type=TaskType.GENERAL, confidence=0.95, reasoning="General query")
            candidates = router._resolve_candidates(cls)
            assert len(candidates) >= 2
            assert candidates[0].provider == ProviderName.GEMINI
            assert candidates[0].model_id == MODELS["gemini-pro"].model_id
            assert candidates[1].provider == ProviderName.GROQ
            assert candidates[1].model_id == MODELS["groq-deepseek"].model_id
            # Offline Ollama stays at the very end when not prioritized
            assert candidates[-1].provider == ProviderName.OLLAMA
        finally:
            custom_keys_manager._keys = original_keys

    def test_auth_failure_skips_dead_provider_on_subsequent_turns(self):
        router = self._make_bare_router([ProviderName.NVIDIA_NIM, ProviderName.GROQ, ProviderName.GEMINI])
        router._providers[ProviderName.NVIDIA_NIM].generate_text.side_effect = AuthenticationError(
            "NVIDIA NIM", "403 Forbidden — Authorization failed."
        )
        router._providers[ProviderName.GROQ].generate_text.return_value = GenerationResult(
            content="Good evening! Ready to help.",
            model_used=MODELS["groq-deepseek"].model_id,
            provider="groq",
            latency_ms=120.0,
        )

        original_keys = custom_keys_manager._keys
        try:
            custom_keys_manager._keys = [
                CustomKeyEntry(id="k1", key="nvapi-dead", provider="nvidia_nim", priority=1, is_active=True),
                CustomKeyEntry(id="k2", key="gsk-live", provider="groq", priority=2, is_active=True),
            ]
            cls = ClassificationResult(task_type=TaskType.GENERAL, confidence=0.9, reasoning="Greeting")
            result, decision = router.route_text("GOOD MORNING", cls)
            assert result.provider == "groq"
            assert decision.used_fallback is True
            assert ProviderName.NVIDIA_NIM in router._failed_auth_providers

            # Next request skips NVIDIA_NIM cleanly without calling it again
            router._providers[ProviderName.NVIDIA_NIM].generate_text.reset_mock()
            next_candidates = router._resolve_candidates(cls)
            assert all(c.provider != ProviderName.NVIDIA_NIM for c in next_candidates)
            result2, decision2 = router.route_text("Hello", cls)
            assert result2.provider == "groq"
            assert decision2.used_fallback is False
            router._providers[ProviderName.NVIDIA_NIM].generate_text.assert_not_called()
        finally:
            custom_keys_manager._keys = original_keys

    def test_vision_input_prioritizes_gemini(self):
        router = self._make_bare_router([ProviderName.GROQ, ProviderName.GEMINI])
        original_keys = custom_keys_manager._keys
        try:
            custom_keys_manager._keys = [
                CustomKeyEntry(id="k1", key="gsk-live", provider="groq", priority=1, is_active=True),
                CustomKeyEntry(id="k2", key="AIza-live", provider="gemini", priority=2, is_active=True),
            ]
            cls = ClassificationResult(task_type=TaskType.GENERAL, confidence=0.9, reasoning="Screenshot")
            candidates = router._resolve_candidates(cls, image_data=b"\x89PNG\r\n")
            assert candidates[0].provider == ProviderName.GEMINI
        finally:
            custom_keys_manager._keys = original_keys

    def test_forced_ollama_override_never_leaks_to_cloud(self):
        router = self._make_bare_router([ProviderName.GROQ, ProviderName.GEMINI, ProviderName.OLLAMA])
        router._providers[ProviderName.OLLAMA].generate_text.side_effect = ProviderError(
            "Ollama", "Connection refused"
        )
        cls = ClassificationResult(
            task_type=TaskType.GENERAL,
            confidence=1.0,
            reasoning="Forced @ollama",
            was_forced=True,
            provider_override="ollama",
        )
        candidates = router._resolve_candidates(cls)
        assert [c.provider for c in candidates] == [ProviderName.OLLAMA]
        with pytest.raises(ProviderError):
            router.route_text("private local prompt", cls)
        router._providers[ProviderName.GROQ].generate_text.assert_not_called()
        router._providers[ProviderName.GEMINI].generate_text.assert_not_called()


class TestProviderFixes:
    """Tests for NvidiaProvider 403 detection, think-tag stripping, and Gemini health check."""

    def test_nvidia_provider_maps_403_to_authentication_error(self):
        from openai import APIError

        prov = NvidiaProvider(api_key="nvapi-test-key")
        err = APIError("Authorization failed", request=MagicMock(), body=None)
        err.status_code = 403
        prov._client = MagicMock()
        prov._client.chat.completions.create.side_effect = err

        with pytest.raises(AuthenticationError) as exc_info:
            prov.generate_text("hi", model_id="nvidia/nemotron-3-super-120b-a12b")
        assert "403" in str(exc_info.value)

    def test_nvidia_provider_strips_leading_think_block(self):
        prov = NvidiaProvider(api_key="nvapi-test-key")
        mock_msg = MagicMock()
        mock_msg.content = "<think>internal thoughts</think>\nGood evening, Suyash!"
        mock_choice = MagicMock()
        mock_choice.message = mock_msg
        mock_choice.finish_reason = "stop"
        mock_resp = MagicMock()
        mock_resp.choices = [mock_choice]
        mock_resp.usage = None
        prov._client = MagicMock()
        prov._client.chat.completions.create.return_value = mock_resp

        res = prov.generate_text("GOOD MORNING", model_id="nvidia/nemotron-3-super-120b-a12b")
        assert res.content == "Good evening, Suyash!"

    def test_gemini_health_check_avoids_retired_model(self):
        prov = GeminiProvider(api_key="AIza-test-key")
        prov._client = MagicMock()
        resp = MagicMock()
        resp.candidates = [MagicMock()]
        prov._client.models.generate_content.return_value = resp

        assert prov.health_check() is True
        called_model = prov._client.models.generate_content.call_args.kwargs["model"]
        assert called_model != "gemini-2.0-flash"
        assert called_model == MODELS["gemini-flash"].model_id


class TestClassifierOrder:
    """Tests for Groq-first TaskClassifier and valid Gemini fallback model."""

    def test_ai_classify_prefers_groq_first_and_valid_gemini_fallback(self):
        cls = TaskClassifier.__new__(TaskClassifier)
        cls._failed_auth_providers = set()
        cls._classifier_model = MODELS["groq-llama"].model_id
        cls._groq_provider = MagicMock()
        cls._gemini_provider = MagicMock()
        cls._nvidia_provider = None
        cls._ollama_provider = None

        cls._groq_provider.generate_text.side_effect = RuntimeError("temporary groq blip")
        cls._gemini_provider.generate_text.return_value = GenerationResult(
            content='{"task_type": "system_command", "confidence": 0.95, "reasoning": "Open app"}',
            model_used=MODELS["gemini-flash"].model_id,
            provider="gemini",
        )

        res = cls._ai_classify("can u play despasito")
        assert cls._groq_provider.generate_text.called
        assert cls._gemini_provider.generate_text.called
        assert cls._gemini_provider.generate_text.call_args.kwargs["model_id"] == MODELS["gemini-flash"].model_id
        assert res.task_type == TaskType.SYSTEM_COMMAND


class TestServerTemporalAndScrubber:
    """Tests for live time awareness and scrubbed context preservation in server chat logic."""

    def test_time_periods_and_temporal_context_formatting(self):
        import orchestra.server as srv

        assert srv._get_time_period(8) == "Morning"
        assert srv._get_time_period(14) == "Afternoon"
        assert srv._get_time_period(18) == "Evening"
        assert srv._get_time_period(22) == "Night"
        assert srv._get_time_period(2) == "Late Night"

        formatted = srv._get_temporal_context(datetime(2026, 11, 10, 18, 16))
        assert "Tuesday, November 10, 2026" in formatted
        assert "06:16 PM" in formatted
        assert "18:16" in formatted
        assert "Evening" in formatted

    def test_handle_chat_injects_temporal_context_and_preserves_routing_table(self, tmp_path):
        import orchestra.server as srv

        db = MemoryDatabase(db_path=tmp_path / "test_server.db")
        temp_mem = SessionMemory()
        temp_mem.db = db
        temp_profile = UserProfileMemory(db=db)

        orig_mem, orig_prof, orig_route = srv.memory, srv.profile_memory, srv.router
        orig_primary = ROUTING_TABLE[TaskType.GENERAL].primary
        orig_fallback = ROUTING_TABLE[TaskType.GENERAL].fallback

        mock_router = MagicMock(spec=ModelRouter)
        mock_router.route_text.return_value = (
            GenerationResult(
                content="Good *evening*, Suyash — it's 6:16 PM!",
                model_used="GPT-OSS 120B (Groq)",
                provider="groq",
                latency_ms=100.0,
            ),
            MagicMock(
                model_actually_used="GPT-OSS 120B (Groq)",
                provider_actually_used="groq",
                classification_confidence=1.0,
                classification_reasoning="Greeting",
                used_fallback=False,
                api_alert=None,
            ),
        )

        try:
            srv.memory = temp_mem
            srv.profile_memory = temp_profile
            srv.router = mock_router

            with patch.object(srv, "_get_temporal_context", return_value="Tuesday, November 10, 2026 | 06:16 PM (18:16, Evening)"):
                req = srv.ChatRequest(prompt="GOOD MORNING")
                resp = srv._handle_chat_logic(req, "GOOD MORNING", 0.0)

            assert resp.success is True
            sys_prompt = mock_router.route_text.call_args.kwargs["system_prompt"]
            assert "Tuesday, November 10, 2026 | 06:16 PM (18:16, Evening)" in sys_prompt
            assert "Situational & Temporal Awareness" in sys_prompt

            # Verify @groq override does NOT mutate global ROUTING_TABLE
            req_override = srv.ChatRequest(prompt="@groq Hello there")
            srv._handle_chat_logic(req_override, "@groq Hello there", 0.0)
            cls_arg = mock_router.route_text.call_args.kwargs["classification"]
            assert cls_arg.was_forced is True
            assert cls_arg.provider_override == "groq"
            assert ROUTING_TABLE[TaskType.GENERAL].primary == orig_primary
            assert ROUTING_TABLE[TaskType.GENERAL].fallback == orig_fallback
        finally:
            srv.memory, srv.profile_memory, srv.router = orig_mem, orig_prof, orig_route

    def test_web_search_enriched_context_is_not_dropped_by_scrubber(self, tmp_path):
        import orchestra.server as srv

        db = MemoryDatabase(db_path=tmp_path / "test_search.db")
        temp_mem = SessionMemory()
        temp_mem.db = db
        temp_profile = UserProfileMemory(db=db)

        orig_mem, orig_prof, orig_route = srv.memory, srv.profile_memory, srv.router
        mock_router = MagicMock(spec=ModelRouter)
        mock_router.route_text.return_value = (
            GenerationResult(
                content="Weather summary",
                model_used="GPT-OSS 120B (Groq)",
                provider="groq",
                latency_ms=100.0,
            ),
            MagicMock(
                model_actually_used="GPT-OSS 120B (Groq)",
                provider_actually_used="groq",
                classification_confidence=1.0,
                classification_reasoning="Search",
                used_fallback=False,
                api_alert=None,
            ),
        )

        try:
            srv.memory = temp_mem
            srv.profile_memory = temp_profile
            srv.router = mock_router

            fake_search = {
                "success": True,
                "context_text": "Source: WeatherOrg — Indore is 25C right now.",
            }
            with patch.object(srv, "execute_web_search", return_value=fake_search):
                req = srv.ChatRequest(prompt="/search weather in Indore")
                resp = srv._handle_chat_logic(req, "/search weather in Indore", 0.0)

            assert resp.success is True
            sent_prompt = mock_router.route_text.call_args.kwargs["prompt"]
            assert "Indore is 25C right now." in sent_prompt
        finally:
            srv.memory, srv.profile_memory, srv.router = orig_mem, orig_prof, orig_route

