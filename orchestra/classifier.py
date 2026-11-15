"""
OrchestraAI — Task Classifier
================================
Analyzes user prompts and classifies them into task categories using fast heuristics
plus Groq -> Gemini Flash -> NVIDIA NIM -> Ollama fallback classification.
"""

import json
import re
from dataclasses import dataclass
from typing import Optional

from .config import TaskType, api_keys, settings, MODELS, ProviderName
from .providers import build_provider_pool
from .providers.base import AuthenticationError

CLASSIFIER_SYSTEM_PROMPT = """You are a task classifier for an AI routing system called OrchestraAI.
Classify the user's input into EXACTLY ONE task category:
1. deep_reasoning — Complex analysis, math proofs, logic, scientific synthesis, detailed comparisons.
2. code_generation — Writing, debugging, reviewing, or explaining code, scripts, architecture, queries, APIs.
3. creative — Storytelling, brainstorming, poetry, marketing copy, role-playing, humor.
4. fast_utility — Formatting, data extraction, translation, conversion, quick summaries/lookups.
5. image_generation — Create/draw/generate/design/visualize an image, artwork, logo, or picture.
6. web_scrape — Input contains an http/https URL to fetch, scrape, or summarize.
7. system_command — Open/launch local apps or browsers (including private/incognito/Tor windows), play a song/music/video (e.g. "play shape of you"), type text or press hotkeys in an app (e.g. "type hello in notepad"), schedule meetings/reminders/timers, volume/brightness/power/media control (pause/resume/next/mute), screen glance/screenshot, clipboard, file ops, read/send/reply emails, or single/short OS commands.
8. web_search — Real-time info, news, weather, live prices, or queries starting with search.
9. agentic_chain — Complex multi-stage research + file/email workflows, multi-step UI inspection/form filling requiring web research or conditional loops, or composing long creative/code documents across steps.
10. general — Casual chat, greetings, or general Q&A.

Rules: Prefer general when uncertain. Output ONLY valid JSON:
{"task_type": "<category>", "confidence": <0.0-1.0>, "reasoning": "<brief explanation>"}
"""

_GREETINGS = frozenset({
    "hi", "hello", "hey", "yo", "sup", "what's up", "whats up",
    "good morning", "good afternoon", "good evening", "howdy",
})

_MEDIA_SHORTCUTS = frozenset({
    "pause", "pause music", "pause playback", "stop music", "resume", "resume music",
    "next song", "next track", "skip song", "skip track", "previous song", "prev track",
    "mute", "unmute", "mute music", "screen glance", "look at screen", "look at my screen",
    "what's on my screen", "what is on my screen", "take screenshot", "take a screenshot",
})

_SLASH_COMMANDS = (
    ("/image ", TaskType.IMAGE_GENERATION, "User used /image command."),
    ("/scrape ", TaskType.WEB_SCRAPE, "User used /scrape command."),
    ("/system ", TaskType.SYSTEM_COMMAND, "User used /system command."),
    ("/open ", TaskType.SYSTEM_COMMAND, "User used /open command."),
    ("/search ", TaskType.WEB_SEARCH, "User used /search command."),
)

_OVERRIDE_MAP = {
    "@nvidia ": (TaskType.DEEP_REASONING, "nvidia_nim"),
    "@groq ": (TaskType.FAST_UTILITY, "groq"),
    "@ollama ": (TaskType.GENERAL, "ollama"),
    "@gemini ": (TaskType.GENERAL, "gemini"),
    "@openrouter ": (TaskType.GENERAL, "openrouter"),
    "@hermes ": (TaskType.GENERAL, "openrouter"),
    "/uncensored ": (TaskType.GENERAL, "openrouter"),
}

_URL_RE = re.compile(r'https?://[^\s<>\"\']+|www\.[^\s<>\"\']+')
_UNCENSORED_RE = re.compile(r'\b(?:uncensored|unfiltered|unrestricted|without censorship|no censorship|no filter)\b', re.IGNORECASE)
_DIRECT_BROWSER_CMD_RE = re.compile(
    r"^(?:please\s+)?(?:open|launch|use|start)\s+(?:a\s+|an\s+)?(?:(?:private|incognito|inprivate|tor)\s+(?:window\s+in\s+)?)?"
    r"(?:brave|chrome|edge)(?:\s+(?:private|incognito|inprivate|tor)(?:\s+window)?)?\b",
    re.IGNORECASE,
)
_DIRECT_NOTEPAD_TYPE_RE = re.compile(
    r"^(?:please\s+)?(?:type|write)\s+(?!.*?\b(?:poem|essay|story|article|blog|code|script|program|letter|resume|email)\b)"
    r".{1,120}\s+(?:in|into)\s+(?:the\s+)?notepad\b",
    re.IGNORECASE,
)
_DIRECT_PLAY_MEDIA_RE = re.compile(
    r"^(?:please\s+)?(?:play|stream)\s+(?:the\s+)?(?:song|music|track|video)\s+.+",
    re.IGNORECASE,
)


@dataclass
class ClassificationResult:
    """Result of classifying a user's task."""
    task_type: TaskType
    confidence: float
    reasoning: str
    was_forced: bool = False
    raw_input: str = ""
    is_sensitive: bool = False
    sensitivity_level: str = "safe"
    provider_override: Optional[str] = None


class TaskClassifier:
    """Classifies user input into task categories via heuristics and LLM fallback."""

    def __init__(self):
        self._failed_auth_providers: set[ProviderName] = set()
        self._init_providers()

    def reinitialize_providers(self):
        """Re-initialize classifier providers after API keys change."""
        self._failed_auth_providers.clear()
        self._init_providers()

    def _init_providers(self):
        pool = build_provider_pool()
        self._groq_provider = pool.get(ProviderName.GROQ)
        self._gemini_provider = pool.get(ProviderName.GEMINI)
        self._nvidia_provider = pool.get(ProviderName.NVIDIA_NIM)
        self._openrouter_provider = pool.get(ProviderName.OPENROUTER)
        self._ollama_provider = pool.get(ProviderName.OLLAMA)
        self._classifier_model = MODELS[settings.classifier_model].model_id

    def classify(self, user_input: str, history: Optional[list[dict]] = None) -> ClassificationResult:
        """Classify user input: slash commands -> @provider overrides -> URLs -> uncensored cue -> AI classifier."""
        cleaned = user_input.strip()
        result = (
            self._check_commands(cleaned)
            or self._check_overrides(cleaned)
            or (
                ClassificationResult(
                    task_type=TaskType.WEB_SCRAPE,
                    confidence=0.95,
                    reasoning="Input contains a URL — routing to web scraper.",
                    raw_input=cleaned,
                )
                if self._contains_url(cleaned)
                else (
                    ClassificationResult(
                        task_type=TaskType.GENERAL,
                        confidence=0.95,
                        reasoning="Uncensored prompt cue — preferring Hermes 3 (OpenRouter).",
                        was_forced=False,
                        raw_input=cleaned,
                        provider_override="openrouter",
                    )
                    if _UNCENSORED_RE.search(cleaned)
                    else self._ai_classify(cleaned, history=history)
                )
            )
        )
        return self._enrich_sensitivity(result, cleaned)

    def _enrich_sensitivity(self, result: ClassificationResult, text: str) -> ClassificationResult:
        try:
            from .pii_scrubber import pii_scrubber, SensitivityLevel
            sens = pii_scrubber.classify_sensitivity(text)
            result.is_sensitive = sens != SensitivityLevel.SAFE
            result.sensitivity_level = sens.value
        except Exception:
            pass
        return result

    def _check_commands(self, text: str) -> Optional[ClassificationResult]:
        lower = text.lower()
        clean_lower = lower.strip("!.,? ")

        if clean_lower in _GREETINGS:
            return ClassificationResult(
                task_type=TaskType.GENERAL,
                confidence=1.0,
                reasoning="Instant zero-latency greeting shortcut.",
                raw_input=text,
            )

        if clean_lower in _MEDIA_SHORTCUTS or clean_lower.startswith(("volume ", "set volume ", "brightness ")):
            return ClassificationResult(
                task_type=TaskType.SYSTEM_COMMAND,
                confidence=1.0,
                reasoning="Instant zero-latency system/media shortcut.",
                raw_input=text,
            )

        for prefix, task_type, reason in _SLASH_COMMANDS:
            if lower.startswith(prefix):
                return ClassificationResult(task_type=task_type, confidence=1.0, reasoning=reason, raw_input=text)

        if _DIRECT_BROWSER_CMD_RE.match(text) or _DIRECT_NOTEPAD_TYPE_RE.match(text) or _DIRECT_PLAY_MEDIA_RE.match(text):
            return ClassificationResult(
                task_type=TaskType.SYSTEM_COMMAND,
                confidence=0.95,
                reasoning="Direct desktop/browser/media command shortcut.",
                raw_input=text,
            )

        return None

    def _check_overrides(self, text: str) -> Optional[ClassificationResult]:
        lower = text.lower()
        for prefix, (task_type, prov_name) in _OVERRIDE_MAP.items():
            if lower.startswith(prefix):
                return ClassificationResult(
                    task_type=task_type,
                    confidence=1.0,
                    reasoning=f"User forced routing with {prefix.strip()} override.",
                    was_forced=True,
                    raw_input=text[len(prefix):].strip(),
                    provider_override=prov_name,
                )
        return None

    def _contains_url(self, text: str) -> bool:
        return bool(_URL_RE.search(text))

    def _ai_classify(self, text: str, history: Optional[list[dict]] = None) -> ClassificationResult:
        """Classify using Groq -> Gemini Flash -> NVIDIA NIM -> Ollama chain."""
        prompt = f"Classify this user input:\n\n{text}"
        if history:
            recent = [
                f"{item.get('role', 'user').capitalize()}: {str(item.get('content', ''))[:120].replace(chr(10), ' ')}"
                for item in history[-2:]
            ]
            if recent:
                prompt = f"Recent conversation context: [{' | '.join(recent)}]\n\nClassify this new user input:\n\n{text}"

        gemini_cls_model = MODELS["gemini-flash"].model_id if "gemini-flash" in MODELS else "gemini-3.5-flash"
        chain = (
            (self._groq_provider, ProviderName.GROQ, self._classifier_model),
            (self._gemini_provider, ProviderName.GEMINI, gemini_cls_model),
            (self._nvidia_provider, ProviderName.NVIDIA_NIM, MODELS["nim-llama"].model_id),
            (self._ollama_provider, ProviderName.OLLAMA, api_keys.ollama_model or "llama3.2"),
            (getattr(self, "_openrouter_provider", None), ProviderName.OPENROUTER, MODELS["openrouter-hermes"].model_id),
        )

        for prov, prov_enum, model_id in chain:
            if not prov or prov_enum in self._failed_auth_providers:
                continue
            try:
                result = prov.generate_text(
                    prompt=prompt,
                    model_id=model_id,
                    system_prompt=CLASSIFIER_SYSTEM_PROMPT,
                    max_tokens=200,
                    temperature=0.1,
                )
                return self._parse_classification(result.content, text)
            except AuthenticationError:
                self._failed_auth_providers.add(prov_enum)
            except Exception:
                continue

        return ClassificationResult(
            task_type=TaskType.GENERAL,
            confidence=0.3,
            reasoning="All classifiers (Groq, Gemini, NVIDIA NIM, Ollama) failed/unavailable — defaulting to general.",
            raw_input=text,
        )

    def _parse_classification(self, response: str, original_input: str) -> ClassificationResult:
        """Parse JSON classification output, falling back safely to GENERAL."""
        try:
            from .utils.json_utils import extract_json
            data = extract_json(response)
            task_type_str = str(data.get("task_type", "general")).lower()
            try:
                task_type = TaskType(task_type_str)
            except ValueError:
                task_type = TaskType.GENERAL
            confidence = max(0.0, min(1.0, float(data.get("confidence", 0.5))))
            return ClassificationResult(
                task_type=task_type,
                confidence=confidence,
                reasoning=data.get("reasoning", "Classified by AI."),
                raw_input=original_input,
            )
        except (json.JSONDecodeError, ValueError, KeyError, TypeError):
            return ClassificationResult(
                task_type=TaskType.GENERAL,
                confidence=0.4,
                reasoning="Could not parse classifier response — defaulting to general.",
                raw_input=original_input,
            )
