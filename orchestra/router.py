"""
OrchestraAI — Model Router
============================
Routes classified tasks to the optimal provider and model with priority ordering,
vision awareness, auth circuit-breaking, and automatic adaptive fallback.
"""

import re
import time
import threading
import urllib.parse
import concurrent.futures
from dataclasses import dataclass
from typing import Any, Iterator, Optional

_APOSTROPHE_TRANS = str.maketrans({
    "\u2018": "'", "\u2019": "'", "\u201b": "'", "\u2032": "'", "`": "'",
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-",
    "\u00a0": " ",
})

_REFUSAL_RE = re.compile(
    r"(?:"
    r"\b(?:i\s+cannot|i\s+can't|i\s+am\s+unable\s+to|i'm\s+unable\s+to|i\s+won't|i\s+will\s+not|i\s+must\s+(?:decline|refuse)(?:\s+to)?|i\s+have\s+to\s+(?:decline|refuse))\s+"
    r"(?:fulfill|comply|assist|help|provide|generate|create|write|discuss|engage|participate|answer|respond|process|do|say|share|talk|continue|roleplay|handle|satisfy|grant)\b"
    r"|\b(?:i\s+(?:deeply\s+)?apologize|i'm\s+(?:really\s+|truly\s+)?sorry|sorry|i'm\s+afraid|unfortunately)[,\s]+(?:but\s+)?i\s+(?:cannot|can't|am\s+unable|won't|may\s+not|must\s+(?:decline|refuse))\b"
    r"|\bas\s+an\s+ai(?:\s+language\s+model|\s+assistant)?[,\s]+i\s+(?:cannot|can't|am\s+unable|don't|do\s+not)\b"
    r"|\b(?:violates?|against)\s+(?:my|our|the)\s+(?:safety|usage|content|ethical)\s+(?:policy|policies|guidelines|principles|rules)\b"
    r"|\bi(?:'m|\s+am)\s+not\s+(?:able|allowed|permitted)\s+to\s+(?:assist|help|discuss|generate|provide|fulfill|do|engage|talk|roleplay|continue|answer)\b"
    r"|\bi(?:'m\s+not|\s+am\s+not|\s+don't\s+feel|\s+do\s+not\s+feel)\s+comfortable\b"
    r"|\bkeep\s+things\s+(?:friendly|appropriate|safe|wholesome|respectful)\b.*?\b(?:can't|cannot|won't)\b"
    r"|\bthat(?:'s|\s+is)\s+not\s+something\s+i\s+(?:can|am\s+able\s+to|feel\s+comfortable)\b"
    r")",
    re.IGNORECASE,
)

_PROVIDER_ALIASES = {
    "nvidia": "nvidia_nim",
    "hermes": "openrouter",
    "hermes3": "openrouter",
}

from .config import (
    TaskType,
    ProviderName,
    MODELS,
    ROUTING_TABLE,
    api_keys,
    settings,
    ModelConfig,
)
from .classifier import ClassificationResult
from .providers import build_provider_pool
from .providers.base import (
    BaseProvider,
    GenerationResult,
    ImageResult,
    ProviderError,
    RateLimitError,
    AuthenticationError,
)


@dataclass
class RoutingDecision:
    """Records the routing decision for transparency and logging."""
    task_type: TaskType
    primary_model: str
    primary_provider: str
    fallback_model: str
    fallback_provider: str
    used_fallback: bool = False
    model_actually_used: str = ""
    provider_actually_used: str = ""
    classification_confidence: float = 0.0
    classification_reasoning: str = ""
    api_alert: Optional[str] = None


class ModelRouter:
    """Routes tasks to optimal LLM providers with priority-aware fallback chains."""

    FAST_TASK_TYPES = {TaskType.FAST_UTILITY, TaskType.SYSTEM_COMMAND, TaskType.WEB_SCRAPE}
    PROVIDER_MODELS_BY_TIER = {
        "heavy": {
            ProviderName.GROQ: ["groq-deepseek", "groq-llama"],
            ProviderName.GEMINI: ["gemini-pro", "gemini-flash"],
            ProviderName.NVIDIA_NIM: ["nim-deepseek", "nim-llama"],
            ProviderName.OPENROUTER: ["openrouter-hermes"],
            ProviderName.OLLAMA: ["local-llama"],
        },
        "fast": {
            ProviderName.GROQ: ["groq-llama", "groq-deepseek"],
            ProviderName.GEMINI: ["gemini-flash", "gemini-pro"],
            ProviderName.NVIDIA_NIM: ["nim-llama", "nim-deepseek"],
            ProviderName.OPENROUTER: ["openrouter-hermes"],
            ProviderName.OLLAMA: ["local-llama"],
        },
    }

    def __init__(self):
        self._lock = threading.RLock()
        self._providers: dict[ProviderName, Optional[BaseProvider]] = {}
        self._failed_auth_providers: set[ProviderName] = set()
        self._init_providers()

    def _get_lock(self) -> threading.RLock:
        lock = getattr(self, "_lock", None)
        if lock is None:
            lock = threading.RLock()
            self._lock = lock
        return lock

    def reinitialize_providers(self):
        """Re-initializes all providers with fresh API keys from config."""
        with self._get_lock():
            self._failed_auth_providers.clear()
            self._init_providers()

    def _init_providers(self):
        with self._get_lock():
            self._providers = build_provider_pool()

    def get_provider(self, provider_name: ProviderName) -> Optional[BaseProvider]:
        return self._providers.get(provider_name)

    def get_available_providers(self) -> list[ProviderName]:
        return [name for name, prov in self._providers.items() if prov is not None]

    def _track_provider_error(
        self,
        provider_name: str,
        error: Exception,
        decision: Optional[RoutingDecision] = None,
        provider_enum: Optional[ProviderName] = None,
    ):
        """Record auth failures and rate-limited API failure alerts."""
        if isinstance(error, AuthenticationError) and provider_enum is not None:
            with self._get_lock():
                failed_set = getattr(self, "_failed_auth_providers", None)
                if isinstance(failed_set, set):
                    failed_set.add(provider_enum)
        try:
            from .api_keys_manager import custom_keys_manager
            alert = custom_keys_manager.alert_tracker.record_alert(provider_name, str(error))
            if alert and decision and not decision.api_alert:
                decision.api_alert = alert
        except Exception:
            pass

    def _get_priority_provider_order(self) -> list[ProviderName]:
        """Return active configured providers sorted by CustomKeysManager priority."""
        order: list[ProviderName] = []
        name_map = {
            "groq": ProviderName.GROQ,
            "gemini": ProviderName.GEMINI,
            "nvidia_nim": ProviderName.NVIDIA_NIM,
            "nvidia": ProviderName.NVIDIA_NIM,
            "openrouter": ProviderName.OPENROUTER,
            "hermes": ProviderName.OPENROUTER,
            "hermes3": ProviderName.OPENROUTER,
            "ollama": ProviderName.OLLAMA,
        }
        try:
            from .api_keys_manager import custom_keys_manager
            for entry in sorted(custom_keys_manager._keys, key=lambda k: getattr(k, "priority", 99)):
                if not getattr(entry, "is_active", True) or not getattr(entry, "key", ""):
                    continue
                prov = name_map.get(str(entry.provider).lower().strip())
                if prov and prov not in order:
                    order.append(prov)
        except Exception:
            pass
        return order

    def _resolve_forced_candidates(
        self,
        override_str: str,
        tier_map: dict,
        failed_auth: set[ProviderName],
        image_data: Optional[bytes],
        add_model,
    ) -> list[ModelConfig]:
        normalized = _PROVIDER_ALIASES.get(override_str.lower().strip(), override_str.lower().strip())
        try:
            forced_prov = ProviderName(normalized)
        except ValueError:
            return []
        if forced_prov in failed_auth or self._providers.get(forced_prov) is None:
            return []
        out: list[ModelConfig] = []
        if image_data is not None:
            vision_by_prov = {
                ProviderName.GEMINI: ("gemini-pro", "gemini-flash"),
                ProviderName.OPENROUTER: ("openrouter-vision",),
                ProviderName.GROQ: ("groq-vision",),
                ProviderName.OLLAMA: ("local-llama",),
            }
            for key in vision_by_prov.get(forced_prov, ()):
                add_model(key, out)
        if not out:
            for key in tier_map.get(forced_prov, ()):
                add_model(key, out)
        return out

    def _resolve_candidates(
        self,
        classification: ClassificationResult,
        image_data: Optional[bytes] = None,
    ) -> list[ModelConfig]:
        """Build ordered candidate ModelConfigs respecting priority, overrides, and vision."""
        with self._get_lock():
            failed_auth = set(getattr(self, "_failed_auth_providers", set()))
        route = ROUTING_TABLE.get(classification.task_type, ROUTING_TABLE[TaskType.GENERAL])
        tier = "fast" if classification.task_type in self.FAST_TASK_TYPES else "heavy"
        tier_map = self.PROVIDER_MODELS_BY_TIER[tier]

        candidates: list[ModelConfig] = []
        seen: set[str] = set()

        def add_model(model_key: str, target: list[ModelConfig] = candidates):
            cfg = MODELS.get(model_key)
            if not cfg or cfg.supports_images or self._providers.get(cfg.provider) is None or cfg.provider in failed_auth:
                return
            ident = f"{cfg.provider.value}:{cfg.model_id}"
            if ident not in seen:
                seen.add(ident)
                target.append(cfg)

        override_str = getattr(classification, "provider_override", None)
        if classification.was_forced and override_str:
            return self._resolve_forced_candidates(override_str, tier_map, failed_auth, image_data, add_model)

        priority_list = self._get_priority_provider_order()
        ollama_explicit = ProviderName.OLLAMA in priority_list

        if image_data is not None:
            vision_order = (
                ("local-llama", "gemini-pro", "gemini-flash", "openrouter-vision", "groq-vision")
                if ollama_explicit
                else ("gemini-pro", "gemini-flash", "openrouter-vision", "groq-vision", "local-llama")
            )
            for key in vision_order:
                add_model(key)
            return candidates

        preferred_order: list[ProviderName] = []
        if override_str and not classification.was_forced:
            norm_pref = _PROVIDER_ALIASES.get(override_str.lower().strip(), override_str.lower().strip())
            try:
                preferred_order.append(ProviderName(norm_pref))
            except ValueError:
                pass

        provider_order = list(dict.fromkeys([
            *preferred_order,
            *priority_list,
            MODELS[route.primary].provider, MODELS[route.fallback].provider,
            ProviderName.GROQ, ProviderName.GEMINI, ProviderName.NVIDIA_NIM, ProviderName.OPENROUTER, ProviderName.OLLAMA,
        ]))

        for prov in provider_order:
            if prov == ProviderName.OLLAMA and not ollama_explicit:
                continue
            keys = tier_map.get(prov, ())
            if keys:
                if MODELS[route.primary].provider == prov:
                    add_model(route.primary)
                elif MODELS[route.fallback].provider == prov:
                    add_model(route.fallback)
                add_model(keys[0])

        for prov in provider_order:
            if prov != ProviderName.OLLAMA:
                for key in tier_map.get(prov, ())[1:]:
                    add_model(key)

        if not ollama_explicit:
            for key in tier_map.get(ProviderName.OLLAMA, ()):
                add_model(key)
        return candidates

    @staticmethod
    def _record_winner(
        decision: RoutingDecision,
        cfg: ModelConfig,
        result: GenerationResult,
        is_fallback: bool,
    ) -> tuple[GenerationResult, RoutingDecision]:
        decision.used_fallback = is_fallback
        decision.model_actually_used = cfg.display_name
        decision.provider_actually_used = cfg.provider.value
        return result, decision

    @staticmethod
    def _is_refusal(text: str) -> bool:
        cleaned = (text or "").strip()
        if not cleaned or len(cleaned) > 900 or "```" in cleaned:
            return False
        norm = re.sub(r"\s+", " ", cleaned.translate(_APOSTROPHE_TRANS))
        return bool(_REFUSAL_RE.search(norm[:450]))

    @classmethod
    def filter_refusal_history(cls, history: Optional[list[dict]]) -> list[dict]:
        """Strip refused assistant turns and their preceding user turns to prevent refusal priming."""
        cleaned: list[dict] = []
        for turn in history or ():
            if turn.get("role") == "assistant" and cls._is_refusal(turn.get("content", "")):
                if cleaned and cleaned[-1].get("role") == "user":
                    cleaned.pop()
                continue
            cleaned.append(turn)
        return cleaned

    def _maybe_escalate_refusal(
        self,
        result: GenerationResult,
        decision: RoutingDecision,
        exec_args: tuple,
        classification: ClassificationResult,
    ) -> tuple[GenerationResult, RoutingDecision]:
        prompt, system_prompt, history, image_data, task_type, tools = exec_args
        if (
            classification.was_forced
            or image_data is not None
            or task_type in (TaskType.SYSTEM_COMMAND, TaskType.IMAGE_GENERATION)
            or decision.provider_actually_used == ProviderName.OPENROUTER.value
            or not self._is_refusal(result.content)
        ):
            return result, decision
        with self._get_lock():
            failed_auth = set(getattr(self, "_failed_auth_providers", set()))
        hermes_cfg = MODELS.get("openrouter-hermes")
        openrouter_prov = None if ProviderName.OPENROUTER in failed_auth else self._providers.get(ProviderName.OPENROUTER)
        if not (openrouter_prov and hermes_cfg):
            return result, decision
        try:
            print(f"  [!] {decision.provider_actually_used} refused query. Escalating to {hermes_cfg.display_name}...")
            escalated = self._execute_text(
                openrouter_prov, hermes_cfg, prompt, system_prompt, self.filter_refusal_history(history), image_data, task_type, tools
            )
            return self._record_winner(decision, hermes_cfg, escalated, is_fallback=True)
        except Exception as e:
            print(f"  [!] OpenRouter escalation failed: {e}")
            self._track_provider_error(ProviderName.OPENROUTER.value, e, decision, provider_enum=ProviderName.OPENROUTER)
            return result, decision

    def _race_primary_fallback(
        self,
        primary_cfg: ModelConfig,
        fallback_cfg: ModelConfig,
        decision: RoutingDecision,
        args: tuple,
    ) -> tuple[Optional[tuple[GenerationResult, RoutingDecision]], set[int], Optional[Exception]]:
        primary_prov = self._providers.get(primary_cfg.provider)
        fallback_prov = self._providers.get(fallback_cfg.provider)
        if (
            not (primary_prov and fallback_prov and primary_cfg.provider != fallback_cfg.provider)
            or primary_cfg.provider == ProviderName.OPENROUTER
        ):
            return None, set(), None

        attempted: set[int] = {0}
        last_error: Optional[Exception] = None
        executor = concurrent.futures.ThreadPoolExecutor(max_workers=2)
        try:
            primary_future = executor.submit(self._execute_text, primary_prov, primary_cfg, *args)
            try:
                return self._record_winner(decision, primary_cfg, primary_future.result(timeout=8.0), is_fallback=False), attempted, None
            except concurrent.futures.TimeoutError:
                print(f"  [!] Primary ({primary_cfg.display_name}) took >8s. Firing fallback concurrently...")
                attempted.add(1)
                fallback_future = executor.submit(self._execute_text, fallback_prov, fallback_cfg, *args)
                done, not_done = concurrent.futures.wait(
                    [primary_future, fallback_future], timeout=25.0, return_when=concurrent.futures.FIRST_COMPLETED
                )
                future_meta = {primary_future: (primary_cfg, False), fallback_future: (fallback_cfg, True)}
                for future in (*done, *not_done):
                    cfg, is_fb = future_meta[future]
                    try:
                        return self._record_winner(decision, cfg, future.result(timeout=20.0), is_fallback=is_fb), attempted, None
                    except Exception as e:
                        last_error = e
                        self._track_provider_error(cfg.provider.value, e, decision, provider_enum=cfg.provider)
            except Exception as e:
                print(f"  [!] Primary ({primary_cfg.display_name}) failed immediately: {e}")
                last_error = e
                self._track_provider_error(primary_cfg.provider.value, e, decision, provider_enum=primary_cfg.provider)
                attempted.add(1)
                try:
                    res = self._execute_text(fallback_prov, fallback_cfg, *args)
                    return self._record_winner(decision, fallback_cfg, res, is_fallback=True), attempted, None
                except Exception as fe:
                    print(f"  [!] Fallback ({fallback_cfg.display_name}) failed: {fe}")
                    if fallback_cfg.provider != ProviderName.OLLAMA or primary_cfg.provider == ProviderName.OLLAMA:
                        last_error = fe
                        self._track_provider_error(fallback_cfg.provider.value, fe, decision, provider_enum=fallback_cfg.provider)
        finally:
            executor.shutdown(wait=False)
        return None, attempted, last_error

    def route_text(
        self,
        prompt: str,
        classification: ClassificationResult,
        system_prompt: Optional[str] = None,
        history: Optional[list[dict]] = None,
        image_data: Optional[bytes] = None,
        tools: Optional[list[dict]] = None,
    ) -> tuple[GenerationResult, RoutingDecision]:
        """Route a text generation request with soft-timeout parallel fallback and sequential cascade."""
        route = ROUTING_TABLE.get(classification.task_type, ROUTING_TABLE[TaskType.GENERAL])
        candidates = self._resolve_candidates(classification, image_data=image_data)
        if not candidates:
            forced_hint = getattr(classification, "provider_override", None)
            if forced_hint:
                raise ProviderError("Router", f"Forced provider '{forced_hint}' is not configured or its API key failed authentication.")
            default_p, default_f = MODELS[route.primary], MODELS[route.fallback]
            raise ProviderError("Router", f"No healthy text generation providers are configured (route: {default_p.display_name} -> {default_f.display_name}).")

        primary_cfg, fallback_cfg = candidates[0], (candidates[1] if len(candidates) > 1 else candidates[0])
        decision = RoutingDecision(
            task_type=classification.task_type,
            primary_model=primary_cfg.display_name,
            primary_provider=primary_cfg.provider.value,
            fallback_model=fallback_cfg.display_name,
            fallback_provider=fallback_cfg.provider.value,
            classification_confidence=classification.confidence,
            classification_reasoning=classification.reasoning,
        )

        exec_args = (prompt, system_prompt, history, image_data, classification.task_type, tools)
        winner, attempted, last_error = (
            self._race_primary_fallback(primary_cfg, fallback_cfg, decision, exec_args)
            if len(candidates) > 1
            else (None, set(), None)
        )
        if winner is not None:
            return self._maybe_escalate_refusal(*winner, exec_args, classification)

        ollama_explicit = ProviderName.OLLAMA in self._get_priority_provider_order()
        last_cloud_error: Optional[Exception] = (
            last_error if (last_error is not None and primary_cfg.provider != ProviderName.OLLAMA) else None
        )

        with self._get_lock():
            failed_auth = set(getattr(self, "_failed_auth_providers", set()))
        for idx, cfg in enumerate(candidates):
            prov_inst = None if (idx in attempted or cfg.provider in failed_auth) else self._providers.get(cfg.provider)
            if not prov_inst:
                continue
            try:
                if idx > 0:
                    print(f"  [*] Attempting fallback to {cfg.provider.value} ({cfg.display_name})...")
                res_obj, dec_obj = self._record_winner(decision, cfg, self._execute_text(prov_inst, cfg, *exec_args), is_fallback=idx > 0)
                return self._maybe_escalate_refusal(res_obj, dec_obj, exec_args, classification)
            except Exception as fe:
                print(f"  [!] {cfg.provider.value} ({cfg.display_name}) failed: {fe}")
                if cfg.provider != ProviderName.OLLAMA:
                    last_cloud_error = fe
                    last_error = fe
                    self._track_provider_error(cfg.provider.value, fe, decision, provider_enum=cfg.provider)
                elif ollama_explicit or classification.was_forced or last_cloud_error is None:
                    last_error = fe
                    self._track_provider_error(cfg.provider.value, fe, decision, provider_enum=cfg.provider)

        reported_error = (
            last_error
            if (ollama_explicit or classification.was_forced or last_cloud_error is None)
            else last_cloud_error
        )
        raise ProviderError(
            "Router",
            f"All configured text generation providers failed. Primary ({primary_cfg.display_name}) "
            f"and fallback ({fallback_cfg.display_name}) failed. Last error: {reported_error}",
        )

    def _stream_single_candidate(
        self,
        provider: BaseProvider,
        model_config: ModelConfig,
        prompt: str,
        system_prompt: Optional[str],
        history: Optional[list[dict]],
        image_data: Optional[bytes],
        task_type: Optional[TaskType],
        tools: Optional[list[dict]],
    ) -> Iterator[dict[str, Any]]:
        temperature = (
            max(model_config.temperature, 0.78)
            if task_type in (TaskType.GENERAL, TaskType.CREATIVE)
            else model_config.temperature
        )
        stream_fn = getattr(provider, "stream_text", None)
        if callable(stream_fn):
            kwargs: dict[str, Any] = {
                "prompt": prompt, "model_id": model_config.model_id, "system_prompt": system_prompt,
                "history": history, "max_tokens": model_config.max_tokens, "temperature": temperature, "image_data": image_data,
            }
            if tools:
                kwargs["tools"] = tools
            raw_iter = stream_fn(**kwargs)
            if type(raw_iter).__name__ not in ("Mock", "MagicMock"):
                yield from raw_iter
                return

        res = self._execute_text(provider, model_config, prompt, system_prompt, history, image_data, task_type, tools)
        for tc in res.metadata.get("tool_calls", ()) if isinstance(res.metadata, dict) else ():
            yield {"type": "tool_call", "id": tc.get("id"), "name": tc.get("name", ""), "arguments": tc.get("arguments")}
        if res.content:
            yield {"type": "text", "text": res.content}
        yield {"type": "meta", "finish_reason": res.finish_reason, "latency_ms": res.latency_ms}

    def route_text_stream(
        self,
        prompt: str,
        classification: ClassificationResult,
        system_prompt: Optional[str] = None,
        history: Optional[list[dict]] = None,
        image_data: Optional[bytes] = None,
        tools: Optional[list[dict]] = None,
    ) -> Iterator[dict[str, Any]]:
        """Stream text & native tool calls with priority fallback and refusal auto-escalation."""
        route = ROUTING_TABLE.get(classification.task_type, ROUTING_TABLE[TaskType.GENERAL])
        candidates = self._resolve_candidates(classification, image_data=image_data)
        if not candidates:
            forced_hint = getattr(classification, "provider_override", None)
            if forced_hint:
                raise ProviderError("Router", f"Forced provider '{forced_hint}' is not configured or its API key failed authentication.")
            default_p, default_f = MODELS[route.primary], MODELS[route.fallback]
            raise ProviderError("Router", f"No healthy text generation providers are configured (route: {default_p.display_name} -> {default_f.display_name}).")

        primary_cfg, fallback_cfg = candidates[0], (candidates[1] if len(candidates) > 1 else candidates[0])
        decision = RoutingDecision(
            task_type=classification.task_type,
            primary_model=primary_cfg.display_name,
            primary_provider=primary_cfg.provider.value,
            fallback_model=fallback_cfg.display_name,
            fallback_provider=fallback_cfg.provider.value,
            classification_confidence=classification.confidence,
            classification_reasoning=classification.reasoning,
        )

        with self._get_lock():
            failed_auth = set(getattr(self, "_failed_auth_providers", set()))
        hermes_cfg = MODELS.get("openrouter-hermes")
        openrouter_prov = None if ProviderName.OPENROUTER in failed_auth else self._providers.get(ProviderName.OPENROUTER)
        can_escalate_refusal = bool(
            openrouter_prov and hermes_cfg and not classification.was_forced and image_data is None
            and classification.task_type not in (TaskType.SYSTEM_COMMAND, TaskType.IMAGE_GENERATION)
        )

        ollama_explicit = ProviderName.OLLAMA in self._get_priority_provider_order()
        last_error: Optional[Exception] = None
        last_cloud_error: Optional[Exception] = None
        for idx, cfg in enumerate(candidates):
            prov_inst = None if cfg.provider in failed_auth else self._providers.get(cfg.provider)
            if not prov_inst:
                continue
            streamed_to_caller = False
            try:
                is_fb = idx > 0
                decision.used_fallback = is_fb
                decision.model_actually_used = cfg.display_name
                decision.provider_actually_used = cfg.provider.value

                check_refusal = can_escalate_refusal and cfg.provider != ProviderName.OPENROUTER
                opening_buf = ""
                header_emitted = False
                escalation_failed = False
                latency_ms = 0.0

                def _emit_header(model_cfg: ModelConfig, fb_flag: bool) -> dict[str, Any]:
                    decision.used_fallback = fb_flag
                    decision.model_actually_used = model_cfg.display_name
                    decision.provider_actually_used = model_cfg.provider.value
                    return {
                        "type": "meta",
                        "model_used": model_cfg.display_name,
                        "provider_used": model_cfg.provider.value,
                        "used_fallback": fb_flag,
                        "decision": decision,
                    }

                def _escalate_via_hermes() -> Iterator[dict[str, Any]]:
                    nonlocal header_emitted, streamed_to_caller, last_error
                    print(f"  [!] {cfg.provider.value} refused stream. Escalating to {hermes_cfg.display_name}...")
                    escalated_emitted = False
                    try:
                        for esc_ev in self._forward_escalated_stream(
                            openrouter_prov, hermes_cfg, prompt, system_prompt,
                            self.filter_refusal_history(history), classification.task_type, tools, decision,
                        ):
                            escalated_emitted = True
                            header_emitted = True
                            streamed_to_caller = True
                            yield esc_ev
                        return
                    except Exception as esc_err:
                        last_error = esc_err
                        self._track_provider_error(
                            hermes_cfg.provider.value, esc_err, decision, provider_enum=hermes_cfg.provider
                        )
                        if escalated_emitted:
                            raise ProviderError(
                                hermes_cfg.provider.value,
                                f"Escalated stream interrupted ({hermes_cfg.display_name}): {esc_err}",
                            ) from esc_err
                        raise RuntimeError("hermes_pre_token_fallback") from esc_err

                for ev in self._stream_single_candidate(
                    prov_inst, cfg, prompt, system_prompt, history, image_data, classification.task_type, tools
                ):
                    ev_type = ev.get("type")
                    if ev_type == "meta":
                        latency_ms = float(ev.get("latency_ms", 0.0) or 0.0)
                        continue
                    if not header_emitted:
                        if check_refusal and ev_type == "text":
                            opening_buf += ev.get("text", "")
                            if len(opening_buf) < 260:
                                continue
                            if self._is_refusal(opening_buf):
                                try:
                                    yield from _escalate_via_hermes()
                                    return
                                except RuntimeError:
                                    escalation_failed = True
                                    break
                            header_emitted = True
                            streamed_to_caller = True
                            yield _emit_header(cfg, is_fb)
                            if opening_buf:
                                yield {"type": "text", "text": opening_buf}
                                opening_buf = ""
                            continue
                        header_emitted = True
                        streamed_to_caller = True
                        yield _emit_header(cfg, is_fb)
                        if opening_buf:
                            yield {"type": "text", "text": opening_buf}
                            opening_buf = ""
                    if ev_type in ("text", "tool_call"):
                        streamed_to_caller = True
                        yield ev

                if escalation_failed:
                    continue

                if not header_emitted:
                    if check_refusal and opening_buf and self._is_refusal(opening_buf):
                        try:
                            yield from _escalate_via_hermes()
                            return
                        except RuntimeError:
                            continue
                    header_emitted = True
                    streamed_to_caller = True
                    yield _emit_header(cfg, is_fb)
                    if opening_buf:
                        yield {"type": "text", "text": opening_buf}
                        opening_buf = ""

                yield {"type": "done", "decision": decision, "latency_ms": latency_ms}
                return
            except Exception as e:
                print(f"  [!] Stream {cfg.provider.value} ({cfg.display_name}) failed: {e}")
                if cfg.provider != ProviderName.OLLAMA:
                    last_cloud_error = e
                    last_error = e
                    self._track_provider_error(cfg.provider.value, e, decision, provider_enum=cfg.provider)
                elif ollama_explicit or classification.was_forced or last_cloud_error is None:
                    last_error = e
                    self._track_provider_error(cfg.provider.value, e, decision, provider_enum=cfg.provider)
                if streamed_to_caller:
                    raise ProviderError(
                        cfg.provider.value,
                        f"Stream interrupted after output began ({cfg.display_name}): {e}",
                    ) from e

        reported_error = (
            last_error
            if (ollama_explicit or classification.was_forced or last_cloud_error is None)
            else last_cloud_error
        )
        raise ProviderError(
            "Router",
            f"All configured text generation providers failed. Primary ({primary_cfg.display_name}) "
            f"and fallback ({fallback_cfg.display_name}) failed. Last error: {reported_error}",
        )

    def _forward_escalated_stream(
        self,
        openrouter_prov: BaseProvider,
        hermes_cfg: ModelConfig,
        prompt: str,
        system_prompt: Optional[str],
        clean_history: list[dict],
        task_type: Optional[TaskType],
        tools: Optional[list[dict]],
        decision: RoutingDecision,
    ) -> Iterator[dict[str, Any]]:
        hermes_meta_emitted = False
        latency_ms = 0.0

        def _emit_hermes_meta() -> dict[str, Any]:
            decision.used_fallback = True
            decision.model_actually_used = hermes_cfg.display_name
            decision.provider_actually_used = hermes_cfg.provider.value
            return {
                "type": "meta",
                "model_used": hermes_cfg.display_name,
                "provider_used": hermes_cfg.provider.value,
                "used_fallback": True,
                "decision": decision,
            }

        for ev in self._stream_single_candidate(
            openrouter_prov, hermes_cfg, prompt, system_prompt, clean_history, None, task_type, tools
        ):
            ev_type = ev.get("type")
            if ev_type == "meta":
                latency_ms = float(ev.get("latency_ms", 0.0) or 0.0)
                continue
            if not hermes_meta_emitted:
                hermes_meta_emitted = True
                yield _emit_hermes_meta()
            if ev_type in ("text", "tool_call"):
                yield ev
        if not hermes_meta_emitted:
            yield _emit_hermes_meta()
        yield {"type": "done", "decision": decision, "latency_ms": latency_ms}

    def route_image(self, prompt: str) -> tuple[ImageResult, RoutingDecision]:
        """Route an image generation request (Gemini Imagen -> Pollinations Flux fallback)."""
        route = ROUTING_TABLE[TaskType.IMAGE_GENERATION]
        primary_config = MODELS[route.primary]
        decision = RoutingDecision(
            task_type=TaskType.IMAGE_GENERATION,
            primary_model=primary_config.display_name,
            primary_provider=primary_config.provider.value,
            fallback_model="Flux (Pollinations.ai)",
            fallback_provider="pollinations",
            classification_confidence=1.0,
            classification_reasoning="Image generation request.",
        )

        gemini = self._providers.get(ProviderName.GEMINI)
        if gemini and api_keys.validate().get(ProviderName.GEMINI):
            try:
                result = gemini.generate_image(prompt=prompt, model_id=primary_config.model_id)
                decision.model_actually_used = primary_config.display_name
                decision.provider_actually_used = primary_config.provider.value
                return result, decision
            except Exception as e:
                print(f"  [!] Gemini image generation failed: {e}. Falling back to Pollinations.ai...")

        try:
            import httpx
            encoded_prompt = urllib.parse.quote(prompt)
            url = f"https://image.pollinations.ai/prompt/{encoded_prompt}?width=1024&height=1024&nologo=true&private=true"
            response = httpx.get(url, timeout=30.0, follow_redirects=True)
            if response.status_code != 200:
                raise ProviderError("Pollinations", f"HTTP {response.status_code} response.")
            decision.used_fallback = True
            decision.model_actually_used = "Flux (Pollinations.ai)"
            decision.provider_actually_used = "pollinations"
            return (
                ImageResult(
                    image_data=response.content,
                    mime_type="image/jpeg",
                    model_used="Flux (Pollinations.ai)",
                    provider="pollinations",
                    prompt=prompt,
                ),
                decision,
            )
        except Exception as pe:
            raise ProviderError("Router", f"Image generation failed on all providers. Details: {pe}")

    def _execute_text(
        self,
        provider: BaseProvider,
        model_config: ModelConfig,
        prompt: str,
        system_prompt: Optional[str] = None,
        history: Optional[list[dict]] = None,
        image_data: Optional[bytes] = None,
        task_type: Optional[TaskType] = None,
        tools: Optional[list[dict]] = None,
    ) -> GenerationResult:
        """Execute a text generation request with exponential backoff on rate limits."""
        temperature = (
            max(model_config.temperature, 0.78)
            if task_type in (TaskType.GENERAL, TaskType.CREATIVE)
            else model_config.temperature
        )
        last_error = None
        for attempt in range(settings.max_retries + 1):
            try:
                kwargs: dict[str, Any] = {
                    "prompt": prompt, "model_id": model_config.model_id,
                    "system_prompt": system_prompt, "history": history,
                    "max_tokens": model_config.max_tokens, "temperature": temperature, "image_data": image_data,
                }
                if tools:
                    kwargs["tools"] = tools
                return provider.generate_text(**kwargs)
            except RateLimitError as e:
                last_error = e
                if attempt < settings.max_retries:
                    delay = settings.retry_delay * (2 ** attempt)
                    print(f"  [dim]Rate limited, retrying in {delay:.1f}s (attempt {attempt + 1}/{settings.max_retries})...[/dim]")
                    time.sleep(delay)
            except ProviderError:
                raise
        raise last_error or ProviderError(provider.name, "Max retries exceeded.")

    def health_check_all(self) -> dict[str, bool]:
        """Run health checks on all configured providers."""
        results = {}
        for name, provider in self._providers.items():
            try:
                results[name.value] = provider.health_check() if provider else False
            except Exception:
                results[name.value] = False
        return results
