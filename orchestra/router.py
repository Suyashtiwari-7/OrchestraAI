"""
OrchestraAI — Model Router
============================
Routes classified tasks to the optimal provider and model.
Implements automatic fallback chains — if the primary model fails
(rate limit, timeout, API error), the router seamlessly retries
with the fallback model from a different provider.
"""

import time
from dataclasses import dataclass
from typing import Optional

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
from .providers.base import (
    BaseProvider,
    GenerationResult,
    ImageResult,
    ProviderError,
    RateLimitError,
    AuthenticationError,
)
from .providers.nvidia_provider import NvidiaProvider
from .providers.groq_provider import GroqProvider
from .providers.ollama_provider import OllamaProvider
from .providers.gemini_provider import GeminiProvider  # Kept solely for image generation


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
    """
    Routes tasks to the optimal LLM provider based on classification.

    The router maintains a pool of provider instances and handles:
    - Selecting the highest-intelligence model respecting user key priority
    - Automatic fallback when the primary provider fails
    - Auth-failure tracking so dead keys do not add latency
    - Retry logic with configurable delays
    - Transparent routing decisions for logging
    """

    FAST_TASK_TYPES = {TaskType.FAST_UTILITY, TaskType.SYSTEM_COMMAND, TaskType.WEB_SCRAPE}
    PROVIDER_MODELS_BY_TIER = {
        "heavy": {
            ProviderName.GROQ: ["groq-deepseek", "groq-llama"],
            ProviderName.GEMINI: ["gemini-pro", "gemini-flash"],
            ProviderName.NVIDIA_NIM: ["nim-deepseek", "nim-llama"],
            ProviderName.OLLAMA: ["local-llama"],
        },
        "fast": {
            ProviderName.GROQ: ["groq-llama", "groq-deepseek"],
            ProviderName.GEMINI: ["gemini-flash", "gemini-pro"],
            ProviderName.NVIDIA_NIM: ["nim-llama", "nim-deepseek"],
            ProviderName.OLLAMA: ["local-llama"],
        },
    }

    def __init__(self):
        """Initialize the router with available provider instances."""
        self._providers: dict[ProviderName, Optional[BaseProvider]] = {}
        self._failed_auth_providers: set[ProviderName] = set()
        self._init_providers()

    def reinitialize_providers(self):
        """Re-initializes all providers with fresh API keys from config."""
        self._failed_auth_providers.clear()
        self._init_providers()

    def _init_providers(self):
        """
        Create provider instances for all configured API keys.

        Providers with missing or invalid keys are set to None
        and will be skipped during routing.
        """
        key_status = api_keys.validate()

        # Initialize NVIDIA NIM (primary heavy-lift provider)
        if key_status.get(ProviderName.NVIDIA_NIM):
            try:
                self._providers[ProviderName.NVIDIA_NIM] = NvidiaProvider(
                    api_key=api_keys.get_key(ProviderName.NVIDIA_NIM)
                )
            except AuthenticationError:
                self._providers[ProviderName.NVIDIA_NIM] = None
        else:
            self._providers[ProviderName.NVIDIA_NIM] = None

        # Initialize Groq (ultra-fast utility)
        if key_status.get(ProviderName.GROQ):
            try:
                self._providers[ProviderName.GROQ] = GroqProvider(
                    api_key=api_keys.get_key(ProviderName.GROQ)
                )
            except AuthenticationError:
                self._providers[ProviderName.GROQ] = None
        else:
            self._providers[ProviderName.GROQ] = None

        # Initialize Ollama (100% offline fallback)
        if key_status.get(ProviderName.OLLAMA):
            self._providers[ProviderName.OLLAMA] = OllamaProvider(
                host=api_keys.get_key(ProviderName.OLLAMA)
            )
        else:
            self._providers[ProviderName.OLLAMA] = None

        # Initialize Gemini (solely for image generation)
        if key_status.get(ProviderName.GEMINI):
            try:
                self._providers[ProviderName.GEMINI] = GeminiProvider(
                    api_key=api_keys.get_key(ProviderName.GEMINI)
                )
            except AuthenticationError:
                self._providers[ProviderName.GEMINI] = None
        else:
            self._providers[ProviderName.GEMINI] = None

    def get_provider(self, provider_name: ProviderName) -> Optional[BaseProvider]:
        """Get a provider instance by name."""
        return self._providers.get(provider_name)

    def get_available_providers(self) -> list[ProviderName]:
        """Return list of providers that are configured and available."""
        return [
            name for name, provider in self._providers.items()
            if provider is not None
        ]

    def _track_provider_error(
        self,
        provider_name: str,
        error: Exception,
        decision: Optional[RoutingDecision] = None,
        provider_enum: Optional[ProviderName] = None,
    ):
        """Record auth failures and rate-limited API failure alerts (max 4 per day)."""
        if isinstance(error, AuthenticationError) and provider_enum is not None:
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
        """Return active configured providers sorted by CustomKeysManager priority (P1 -> P2 -> P3)."""
        order: list[ProviderName] = []
        name_map = {
            "groq": ProviderName.GROQ,
            "gemini": ProviderName.GEMINI,
            "nvidia_nim": ProviderName.NVIDIA_NIM,
            "nvidia": ProviderName.NVIDIA_NIM,
            "ollama": ProviderName.OLLAMA,
        }
        try:
            from .api_keys_manager import custom_keys_manager
            sorted_keys = sorted(custom_keys_manager._keys, key=lambda k: getattr(k, "priority", 99))
            for entry in sorted_keys:
                if not getattr(entry, "is_active", True) or not getattr(entry, "key", ""):
                    continue
                prov = name_map.get(str(entry.provider).lower().strip())
                if prov and prov not in order:
                    order.append(prov)
        except Exception:
            pass
        return order

    def _resolve_candidates(
        self,
        classification: ClassificationResult,
        image_data: Optional[bytes] = None,
    ) -> list[ModelConfig]:
        """
        Build ordered candidate ModelConfigs for the task.

        - Vision inputs prioritize Gemini (the image-capable adapter).
        - Explicit @provider overrides stick strictly to the forced provider.
        - Otherwise respects CustomKeysManager priority order and chooses the
          highest-intelligence model per provider while skipping auth-failed providers.
        """
        failed_auth = getattr(self, "_failed_auth_providers", set())
        route = ROUTING_TABLE.get(classification.task_type, ROUTING_TABLE[TaskType.GENERAL])
        tier = "fast" if classification.task_type in self.FAST_TASK_TYPES else "heavy"
        tier_map = self.PROVIDER_MODELS_BY_TIER[tier]

        def add_model(candidates: list[ModelConfig], seen_ids: set[str], model_key: str):
            cfg = MODELS.get(model_key)
            if not cfg or cfg.supports_images:
                return
            if self._providers.get(cfg.provider) is None:
                return
            if cfg.provider in failed_auth:
                return
            ident = f"{cfg.provider.value}:{cfg.model_id}"
            if ident not in seen_ids:
                seen_ids.add(ident)
                candidates.append(cfg)

        candidates: list[ModelConfig] = []
        seen: set[str] = set()

        # 1. Explicit @provider override (respect user privacy / provider intent)
        override_str = getattr(classification, "provider_override", None)
        if classification.was_forced and override_str:
            alias_map = {"nvidia": "nvidia_nim"}
            normalized = alias_map.get(override_str.lower().strip(), override_str.lower().strip())
            try:
                forced_prov = ProviderName(normalized)
            except ValueError:
                forced_prov = None

            if forced_prov:
                # For explicit forced provider, even if previously auth-failed, check unless disabled;
                # use tier model list (heavy for GENERAL/DEEP_REASONING so max IQ is delivered).
                if forced_prov not in failed_auth and self._providers.get(forced_prov) is not None:
                    for key in tier_map.get(forced_prov, []):
                        cfg = MODELS.get(key)
                        if cfg and f"{cfg.provider.value}:{cfg.model_id}" not in seen:
                            seen.add(f"{cfg.provider.value}:{cfg.model_id}")
                            candidates.append(cfg)
                return candidates

        # 2. Multimodal / screenshot analysis requires a vision-capable provider first
        if image_data is not None:
            for key in ("gemini-pro", "gemini-flash"):
                add_model(candidates, seen, key)

        # 3. Priority-aware provider order: CustomKeysManager P1..PN -> route defaults -> standard order
        priority_list = self._get_priority_provider_order()
        ollama_explicit_priority = ProviderName.OLLAMA in priority_list
        provider_order: list[ProviderName] = []
        for prov in priority_list:
            if prov not in provider_order:
                provider_order.append(prov)
        for prov in (
            MODELS[route.primary].provider,
            MODELS[route.fallback].provider,
            ProviderName.GROQ,
            ProviderName.GEMINI,
            ProviderName.NVIDIA_NIM,
            ProviderName.OLLAMA,
        ):
            if prov not in provider_order:
                provider_order.append(prov)

        # First pass: add the top model per active provider (cross-provider diversity first)
        for prov in provider_order:
            if prov == ProviderName.OLLAMA and not ollama_explicit_priority:
                continue
            keys = tier_map.get(prov, [])
            if keys:
                # Honor route.primary / route.fallback if it belongs to this provider & tier
                if MODELS[route.primary].provider == prov:
                    add_model(candidates, seen, route.primary)
                elif MODELS[route.fallback].provider == prov:
                    add_model(candidates, seen, route.fallback)
                add_model(candidates, seen, keys[0])

        # Second pass: add alternate cloud models before offline Ollama fallback
        for prov in provider_order:
            if prov == ProviderName.OLLAMA:
                continue
            for key in tier_map.get(prov, [])[1:]:
                add_model(candidates, seen, key)

        # Third pass: append local offline Ollama fallback last if not already prioritized
        if not ollama_explicit_priority:
            for key in tier_map.get(ProviderName.OLLAMA, []):
                add_model(candidates, seen, key)

        return candidates

    def route_text(
        self,
        prompt: str,
        classification: ClassificationResult,
        system_prompt: Optional[str] = None,
        history: Optional[list[dict]] = None,
        image_data: Optional[bytes] = None,
    ) -> tuple[GenerationResult, RoutingDecision]:
        """
        Route a text generation request to the optimal high-intelligence model.

        Process:
        1. Build priority-aware candidate chain honoring CustomKeysManager order & task tier.
        2. Attempt generation with the primary model (8.0s soft timeout before concurrent fallback).
        3. Automatically cascade across remaining candidates & track auth failures cleanly.
        4. If all configured candidates fail, raise ProviderError.
        """
        route = ROUTING_TABLE.get(classification.task_type, ROUTING_TABLE[TaskType.GENERAL])
        candidates = self._resolve_candidates(classification, image_data=image_data)

        if not candidates:
            default_primary = MODELS[route.primary]
            default_fallback = MODELS[route.fallback]
            forced_hint = getattr(classification, "provider_override", None)
            if forced_hint:
                raise ProviderError(
                    "Router",
                    f"Forced provider '{forced_hint}' is not configured or its API key failed authentication.",
                )
            raise ProviderError(
                "Router",
                f"No healthy text generation providers are configured (route: {default_primary.display_name} -> {default_fallback.display_name}).",
            )

        primary_config = candidates[0]
        fallback_config = candidates[1] if len(candidates) > 1 else candidates[0]

        decision = RoutingDecision(
            task_type=classification.task_type,
            primary_model=primary_config.display_name,
            primary_provider=primary_config.provider.value,
            fallback_model=fallback_config.display_name,
            fallback_provider=fallback_config.provider.value,
            classification_confidence=classification.confidence,
            classification_reasoning=classification.reasoning,
        )

        # --- Attempt 1 & 2: Adaptive Timeout Fallback (8.0s soft timeout) ---
        import concurrent.futures

        primary_provider = self._providers.get(primary_config.provider)
        fallback_provider = self._providers.get(fallback_config.provider) if len(candidates) > 1 else None
        last_error = None
        attempted_indices: set[int] = set()

        if primary_provider and fallback_provider and primary_config.provider != fallback_config.provider:
            executor = concurrent.futures.ThreadPoolExecutor(max_workers=2)
            try:
                primary_future = executor.submit(
                    self._execute_text, primary_provider, primary_config, prompt, system_prompt, history, image_data
                )
                attempted_indices.add(0)

                try:
                    # Allow up to 8s for 120B / Flash models before triggering concurrent fallback
                    result = primary_future.result(timeout=8.0)
                    decision.used_fallback = False
                    decision.model_actually_used = primary_config.display_name
                    decision.provider_actually_used = primary_config.provider.value
                    return result, decision
                except concurrent.futures.TimeoutError:
                    print(f"  [!] Primary ({primary_config.display_name}) took >8s. Firing fallback concurrently...")
                    attempted_indices.add(1)
                    fallback_future = executor.submit(
                        self._execute_text, fallback_provider, fallback_config, prompt, system_prompt, history, image_data
                    )

                    done, not_done = concurrent.futures.wait(
                        [primary_future, fallback_future],
                        return_when=concurrent.futures.FIRST_COMPLETED,
                    )

                    for future in done:
                        try:
                            result = future.result()
                            if future == primary_future:
                                decision.used_fallback = False
                                decision.model_actually_used = primary_config.display_name
                                decision.provider_actually_used = primary_config.provider.value
                            else:
                                decision.used_fallback = True
                                decision.model_actually_used = fallback_config.display_name
                                decision.provider_actually_used = fallback_config.provider.value
                            return result, decision
                        except Exception as e:
                            last_error = e
                            failed_cfg = primary_config if future == primary_future else fallback_config
                            self._track_provider_error(
                                failed_cfg.provider.value, e, decision, provider_enum=failed_cfg.provider
                            )
                            continue

                    for future in not_done:
                        try:
                            result = future.result()
                            if future == primary_future:
                                decision.used_fallback = False
                                decision.model_actually_used = primary_config.display_name
                                decision.provider_actually_used = primary_config.provider.value
                            else:
                                decision.used_fallback = True
                                decision.model_actually_used = fallback_config.display_name
                                decision.provider_actually_used = fallback_config.provider.value
                            return result, decision
                        except Exception as e:
                            last_error = e
                            failed_cfg = primary_config if future == primary_future else fallback_config
                            self._track_provider_error(
                                failed_cfg.provider.value, e, decision, provider_enum=failed_cfg.provider
                            )

                except Exception as e:
                    print(f"  [!] Primary ({primary_config.display_name}) failed immediately: {e}")
                    last_error = e
                    self._track_provider_error(
                        primary_config.provider.value, e, decision, provider_enum=primary_config.provider
                    )
                    # Primary failed fast — try fallback candidate[1]
                    attempted_indices.add(1)
                    try:
                        result = self._execute_text(
                            provider=fallback_provider,
                            model_config=fallback_config,
                            prompt=prompt,
                            system_prompt=system_prompt,
                            history=history,
                            image_data=image_data,
                        )
                        decision.used_fallback = True
                        decision.model_actually_used = fallback_config.display_name
                        decision.provider_actually_used = fallback_config.provider.value
                        return result, decision
                    except Exception as fe:
                        print(f"  [!] Fallback ({fallback_config.display_name}) failed: {fe}")
                        last_error = fe
                        self._track_provider_error(
                            fallback_config.provider.value, fe, decision, provider_enum=fallback_config.provider
                        )
            finally:
                executor.shutdown(wait=False)

        # --- Attempt 3: Cascade through remaining priority candidates sequentially ---
        failed_auth = getattr(self, "_failed_auth_providers", set())
        for idx, model_cfg in enumerate(candidates):
            if idx in attempted_indices:
                continue
            if model_cfg.provider in failed_auth:
                continue
            provider_inst = self._providers.get(model_cfg.provider)
            if not provider_inst:
                continue

            try:
                if idx > 0:
                    print(
                        f"  [*] Attempting fallback to {model_cfg.provider.value} ({model_cfg.display_name})..."
                    )
                result = self._execute_text(
                    provider=provider_inst,
                    model_config=model_cfg,
                    prompt=prompt,
                    system_prompt=system_prompt,
                    history=history,
                    image_data=image_data,
                )
                decision.used_fallback = idx > 0
                decision.model_actually_used = model_cfg.display_name
                decision.provider_actually_used = model_cfg.provider.value
                return result, decision
            except Exception as fe:
                print(f"  [!] {model_cfg.provider.value} ({model_cfg.display_name}) failed: {fe}")
                last_error = fe
                self._track_provider_error(
                    model_cfg.provider.value, fe, decision, provider_enum=model_cfg.provider
                )
                continue

        raise ProviderError(
            "Router",
            f"All configured text generation providers failed. Primary ({primary_config.display_name}) "
            f"and fallback ({fallback_config.display_name}) failed. Last error: {last_error}"
        )

    def route_image(self, prompt: str) -> tuple[ImageResult, RoutingDecision]:
        """
        Route an image generation request.
        Attempts Gemini first, and falls back to Pollinations.ai (Flux) for free unlimited generation.

        Args:
            prompt: Text description of the image to generate.

        Returns:
            Tuple of (ImageResult, RoutingDecision).
        """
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

        # Attempt 1: Gemini (Imagen)
        gemini = self._providers.get(ProviderName.GEMINI)
        if gemini and api_keys.validate().get(ProviderName.GEMINI):
            try:
                result = gemini.generate_image(
                    prompt=prompt,
                    model_id=primary_config.model_id,
                )
                decision.model_actually_used = primary_config.display_name
                decision.provider_actually_used = primary_config.provider.value
                return result, decision
            except Exception as e:
                print(f"  [!] Gemini image generation failed: {e}. Falling back to Pollinations.ai...")

        # Attempt 2: Pollinations.ai (Free Fallback)
        try:
            import urllib.parse
            import httpx
            encoded_prompt = urllib.parse.quote(prompt)
            url = f"https://image.pollinations.ai/prompt/{encoded_prompt}?width=1024&height=1024&nologo=true&private=true"
            
            response = httpx.get(url, timeout=30.0)
            if response.status_code == 200:
                result = ImageResult(
                    image_data=response.content,
                    mime_type="image/jpeg",
                    model_used="Flux (Pollinations.ai)",
                    provider="pollinations",
                    prompt=prompt,
                )
                decision.used_fallback = True
                decision.model_actually_used = "Flux (Pollinations.ai)"
                decision.provider_actually_used = "pollinations"
                return result, decision
            else:
                raise ProviderError("Pollinations", f"HTTP {response.status_code} response.")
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
    ) -> GenerationResult:
        """
        Execute a text generation request with retry logic.

        Retries up to settings.max_retries times with exponential backoff
        on rate limit errors.
        """
        last_error = None

        for attempt in range(settings.max_retries + 1):
            try:
                return provider.generate_text(
                    prompt=prompt,
                    model_id=model_config.model_id,
                    system_prompt=system_prompt,
                    history=history,
                    max_tokens=model_config.max_tokens,
                    temperature=model_config.temperature,
                    image_data=image_data,
                )
            except RateLimitError as e:
                last_error = e
                if attempt < settings.max_retries:
                    delay = settings.retry_delay * (2 ** attempt)
                    print(
                        f"  [dim]Rate limited, retrying in {delay:.1f}s "
                        f"(attempt {attempt + 1}/{settings.max_retries})...[/dim]"
                    )
                    time.sleep(delay)
                continue
            except ProviderError:
                raise

        raise last_error or ProviderError(provider.name, "Max retries exceeded.")

    def health_check_all(self) -> dict[str, bool]:
        """
        Run health checks on all configured providers.

        Returns:
            Dict mapping provider names to their health status.
        """
        results = {}
        for name, provider in self._providers.items():
            if provider:
                try:
                    results[name.value] = provider.health_check()
                except Exception:
                    results[name.value] = False
            else:
                results[name.value] = False
        return results
