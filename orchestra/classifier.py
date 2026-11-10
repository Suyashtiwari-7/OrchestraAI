"""
OrchestraAI — Task Classifier
================================
The brain of the routing system. Uses Groq's ultra-fast Llama 3.3 70B to
analyze incoming user prompts and classify them into task categories.
The classification determines which model and provider will handle the request.

The classifier solves the "chicken and egg" problem by using the fastest
model (Groq ~200ms) to make routing decisions for the heavier models.
"""

import json
import re
from dataclasses import dataclass
from typing import Optional

from .config import TaskType, api_keys, settings, MODELS, ProviderName
from .providers.groq_provider import GroqProvider
from .providers.nvidia_provider import NvidiaProvider
from .providers.ollama_provider import OllamaProvider
from .providers.base import ProviderError, AuthenticationError


# ============================================
# Classification prompt — the core logic
# ============================================
CLASSIFIER_SYSTEM_PROMPT = """You are a task classifier for an AI routing system called OrchestraAI.
Your job is to analyze the user's input and classify it into EXACTLY ONE task category.

## Task Categories:

1. **deep_reasoning** — Complex analysis, mathematical proofs, multi-step logic, philosophical arguments, scientific explanations, detailed comparisons, research synthesis.

2. **code_generation** — Writing code, debugging code, code review, explaining code, writing algorithms, creating scripts, fixing errors, software architecture, database queries, API design.

3. **creative** — Creative writing, storytelling, brainstorming ideas, poetry, marketing copy, naming things, content creation, social media posts, jokes, role-playing.

4. **fast_utility** — Simple formatting, data extraction, translation, basic classification, converting formats (JSON to CSV, etc.), summarizing short text, spelling/grammar fixes, quick factual lookups, list generation.

5. **image_generation** — The user wants to CREATE or GENERATE an image, picture, illustration, artwork, photo, logo, icon, or visual content. Keywords: "draw", "create an image", "generate a picture", "make a logo", "design a", "visualize".

6. **web_scrape** — The user provides a URL and wants its content fetched, scraped, summarized, or analyzed. Look for URLs (http/https links) in the input.

7. **system_command** — The user wants to trigger local actions on their machine, launch apps, schedule meetings/events, set reminders, set timers, control system settings (volume, brightness, mute), control media playback (pause, resume, play, next track, skip, stop), inspect what is on the active window or screen ('look at screen', 'what is on my screen', 'take screenshot'), perform file operations, check/read/reply/send emails and inbox messages, check calendar items, or automate tasks (e.g. play music, send/read/check emails, schedule tasks). Keywords: "open", "launch", "run", "start", "schedule", "remind", "set volume", "pause", "resume", "next track", "skip", "mute", "unmute", "screenshot", "look at my screen", "delete file", "play", "send email", "read email", "check email", "inbox", "mail".

8. **web_search** — The user asks about current events, news, real-time information, weather, live stock/crypto prices, or questions that require searching the internet/live web for the latest info. Keywords: "news", "current", "weather", "latest", "today", "live price", "search for".

9. **agentic_chain** — Multi-step workflows requiring sequential actions, research combined with file-creation, multi-stage scripting, or complex goals where information needs to be retrieved first (via search or scrape) and then operated on (written to file, sent as email, etc.). Keywords: "first search X, then create Y", "find Z and write to file", "research and compile", "and then".

10. **general** — General conversation, greetings, questions that don't fit other categories, meta-questions about the AI itself.

## Rules:
- If the input requires a complex series of steps, a compound command, opens an application AND performs another action in it (e.g., "open notepad and write Hello World"), OR involves sending messages in chat apps (e.g. Teams, Slack, WhatsApp) where account clarification might be needed, classify as "agentic_chain".
- If the input contains a URL (starts with http:// or https://), classify as "web_scrape".
- If the input explicitly asks to create/generate/draw an image or visual, classify as "image_generation".
- If the input is asking to open/launch/run/start local applications (WITHOUT typing), schedule tasks/meetings, set reminders, check/read/reply/send emails via Outlook, check calendar events, control system settings, control media playback (pause/resume/skip/mute), inspect screen or active window, or run shell/Python scripts, classify as "system_command".
- If the input is a follow-up, preference, or correction regarding an action or platform (e.g. asking to play on YouTube, open in browser, switch app, or comments like "u would have also asked for browser youtube"), classify as "system_command".
- If the input requires real-time information, current news, weather, live data, or queries starting with "search", classify as "web_search".
- If unsure between categories, prefer "general".
- The confidence score should reflect how certain you are (0.0 to 1.0).

## Output Format:
You MUST respond with ONLY a valid JSON object, no markdown, no explanation:
{"task_type": "<category>", "confidence": <0.0-1.0>, "reasoning": "<brief explanation>"}
"""


@dataclass
class ClassificationResult:
    """Result of classifying a user's task."""
    task_type: TaskType
    confidence: float
    reasoning: str
    was_forced: bool = False   # True if user used @provider override
    raw_input: str = ""
    is_sensitive: bool = False
    sensitivity_level: str = "safe"
    provider_override: Optional[str] = None


class TaskClassifier:
    """
    Classifies user input into task categories using Groq ultra-fast inference.

    Also handles manual overrides via @provider prefixes and
    special command detection (e.g., /image, /scrape).
    """

    def __init__(self):
        """Initialize the classifier with Groq (primary), Gemini, NVIDIA NIM, and Ollama clients."""
        self._failed_auth_providers: set[ProviderName] = set()
        self._init_providers()

    def reinitialize_providers(self):
        """Re-initialize classifier providers after API keys change."""
        self._failed_auth_providers.clear()
        self._init_providers()

    def _init_providers(self):
        """Create provider clients based on validated API keys."""
        key_status = api_keys.validate()

        # Groq (Primary ultra-fast ~200ms classification)
        if key_status.get(ProviderName.GROQ):
            try:
                self._groq_provider = GroqProvider(api_key=api_keys.get_key(ProviderName.GROQ))
            except AuthenticationError:
                self._groq_provider = None
        else:
            self._groq_provider = None

        # Gemini (Secondary cloud classifier fallback)
        if key_status.get(ProviderName.GEMINI):
            try:
                from .providers.gemini_provider import GeminiProvider
                self._gemini_provider = GeminiProvider(api_key=api_keys.get_key(ProviderName.GEMINI))
            except AuthenticationError:
                self._gemini_provider = None
        else:
            self._gemini_provider = None

        # NVIDIA NIM fallback
        if key_status.get(ProviderName.NVIDIA_NIM):
            try:
                self._nvidia_provider = NvidiaProvider(api_key=api_keys.get_key(ProviderName.NVIDIA_NIM))
            except AuthenticationError:
                self._nvidia_provider = None
        else:
            self._nvidia_provider = None

        # Offline fallback: Ollama
        ollama_host = api_keys.get_key(ProviderName.OLLAMA)
        if ollama_host:
            self._ollama_provider = OllamaProvider(host=ollama_host)
        else:
            self._ollama_provider = None

        self._classifier_model = MODELS[settings.classifier_model].model_id

    def classify(self, user_input: str, history: Optional[list[dict]] = None) -> ClassificationResult:
        """
        Classify the user's input into a task type.

        Processing order:
        1. Check for special commands (/image, /scrape, /help, etc.)
        2. Check for @provider overrides (@gemini, @groq, @cerebras)
        3. Check for URL patterns (auto-detect web_scrape)
        4. Use AI-powered classification with conversation history context
        """
        cleaned = user_input.strip()

        # --- Step 1: Special commands ---
        command_result = self._check_commands(cleaned)
        if command_result:
            return self._enrich_sensitivity(command_result, cleaned)

        # --- Step 2: Provider overrides ---
        override_result = self._check_overrides(cleaned)
        if override_result:
            return self._enrich_sensitivity(override_result, cleaned)

        # --- Step 3: URL pattern detection ---
        if self._contains_url(cleaned):
            res = ClassificationResult(
                task_type=TaskType.WEB_SCRAPE,
                confidence=0.95,
                reasoning="Input contains a URL — routing to web scraper.",
                raw_input=cleaned,
            )
            return self._enrich_sensitivity(res, cleaned)

        # --- Step 4: AI-powered classification ---
        ai_res = self._ai_classify(cleaned, history=history)
        return self._enrich_sensitivity(ai_res, cleaned)

    def _enrich_sensitivity(self, result: ClassificationResult, text: str) -> ClassificationResult:
        """Enrich classification result with client-side PII sensitivity level."""
        try:
            from .pii_scrubber import pii_scrubber, SensitivityLevel
            sens = pii_scrubber.classify_sensitivity(text)
            result.is_sensitive = (sens != SensitivityLevel.SAFE)
            result.sensitivity_level = sens.value
        except Exception:
            pass
        return result

    def _check_commands(self, text: str) -> Optional[ClassificationResult]:
        """Check for slash commands and instant zero-latency heuristic shortcuts."""
        lower = text.lower()
        clean_lower = lower.strip("!.,? ")

        # Fast Heuristic 1: Casual greetings (instant 0ms response, zero token waste)
        if clean_lower in {"hi", "hello", "hey", "yo", "sup", "what's up", "whats up", "good morning", "good afternoon", "good evening", "howdy"}:
            return ClassificationResult(
                task_type=TaskType.GENERAL,
                confidence=1.0,
                reasoning="Instant zero-latency greeting shortcut.",
                raw_input=text,
            )

        # Fast Heuristic 2: Media playback & screen perception shortcuts
        media_shortcuts = {
            "pause", "pause music", "pause playback", "stop music", "resume", "resume music",
            "next song", "next track", "skip song", "skip track", "previous song", "prev track",
            "mute", "unmute", "mute music", "screen glance", "look at screen", "look at my screen",
            "what's on my screen", "what is on my screen", "take screenshot", "take a screenshot"
        }
        if clean_lower in media_shortcuts or any(clean_lower.startswith(k) for k in ["volume ", "set volume ", "brightness "]):
            return ClassificationResult(
                task_type=TaskType.SYSTEM_COMMAND,
                confidence=1.0,
                reasoning="Instant zero-latency system/media shortcut.",
                raw_input=text,
            )

        if lower.startswith("/image "):
            return ClassificationResult(
                task_type=TaskType.IMAGE_GENERATION,
                confidence=1.0,
                reasoning="User used /image command.",
                raw_input=text,
            )

        if lower.startswith("/scrape "):
            return ClassificationResult(
                task_type=TaskType.WEB_SCRAPE,
                confidence=1.0,
                reasoning="User used /scrape command.",
                raw_input=text,
            )

        if lower.startswith("/system ") or lower.startswith("/open "):
            cmd = "/system" if lower.startswith("/system ") else "/open"
            return ClassificationResult(
                task_type=TaskType.SYSTEM_COMMAND,
                confidence=1.0,
                reasoning=f"User used {cmd} command.",
                raw_input=text,
            )

        if lower.startswith("/search "):
            return ClassificationResult(
                task_type=TaskType.WEB_SEARCH,
                confidence=1.0,
                reasoning="User used /search command.",
                raw_input=text,
            )

        return None

    def _check_overrides(self, text: str) -> Optional[ClassificationResult]:
        """
        Check for @provider prefixes that force a specific provider.

        Examples:
            @gemini What is quantum computing?
            @groq Format this JSON
            @nvidia Explain merge sort
        """
        override_map = {
            "@nvidia ": (TaskType.DEEP_REASONING, "nvidia_nim"),
            "@groq ": (TaskType.FAST_UTILITY, "groq"),
            "@ollama ": (TaskType.GENERAL, "ollama"),
            "@gemini ": (TaskType.GENERAL, "gemini"),
        }

        lower = text.lower()
        for prefix, (task_type, prov_name) in override_map.items():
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
        """Check if the text contains an HTTP/HTTPS URL."""
        url_pattern = r'https?://[^\s<>\"\']+|www\.[^\s<>\"\']+' 
        return bool(re.search(url_pattern, text))

    def _ai_classify(self, text: str, history: Optional[list[dict]] = None) -> ClassificationResult:
        """
        Use Groq first (~200ms) to classify the task with AI and recent conversation context.
        Falls back to Gemini, NVIDIA NIM, then Ollama if needed.
        """
        prompt = f"Classify this user input:\n\n{text}"
        if history:
            recent_turns = []
            for item in history[-2:]:
                role = item.get("role", "user")
                content = str(item.get("content", ""))[:120].replace("\n", " ")
                recent_turns.append(f"{role.capitalize()}: {content}")
            if recent_turns:
                context_str = " | ".join(recent_turns)
                prompt = f"Recent conversation context: [{context_str}]\n\nClassify this new user input:\n\n{text}"

        # Primary: Groq (ultra-fast ~200ms LPU inference)
        if self._groq_provider and ProviderName.GROQ not in self._failed_auth_providers:
            try:
                result = self._groq_provider.generate_text(
                    prompt=prompt,
                    model_id=self._classifier_model,
                    system_prompt=CLASSIFIER_SYSTEM_PROMPT,
                    max_tokens=200,
                    temperature=0.1,
                )
                return self._parse_classification(result.content, text)
            except AuthenticationError:
                self._failed_auth_providers.add(ProviderName.GROQ)
            except Exception:
                pass

        # Fallback: Gemini Flash (valid model ID from config)
        if self._gemini_provider and ProviderName.GEMINI not in self._failed_auth_providers:
            try:
                gemini_cls_model = MODELS["gemini-flash"].model_id if "gemini-flash" in MODELS else "gemini-3.5-flash"
                result = self._gemini_provider.generate_text(
                    prompt=prompt,
                    model_id=gemini_cls_model,
                    system_prompt=CLASSIFIER_SYSTEM_PROMPT,
                    max_tokens=200,
                    temperature=0.1,
                )
                return self._parse_classification(result.content, text)
            except AuthenticationError:
                self._failed_auth_providers.add(ProviderName.GEMINI)
            except Exception:
                pass

        # Fallback: NVIDIA NIM
        if self._nvidia_provider and ProviderName.NVIDIA_NIM not in self._failed_auth_providers:
            try:
                result = self._nvidia_provider.generate_text(
                    prompt=prompt,
                    model_id=MODELS["nim-llama"].model_id,
                    system_prompt=CLASSIFIER_SYSTEM_PROMPT,
                    max_tokens=200,
                    temperature=0.1,
                )
                return self._parse_classification(result.content, text)
            except AuthenticationError:
                self._failed_auth_providers.add(ProviderName.NVIDIA_NIM)
            except Exception:
                pass

        # Offline fallback: Ollama
        if self._ollama_provider:
            try:
                result = self._ollama_provider.generate_text(
                    prompt=prompt,
                    model_id=api_keys.ollama_model or "llama3.2",
                    system_prompt=CLASSIFIER_SYSTEM_PROMPT,
                    max_tokens=200,
                    temperature=0.1,
                )
                return self._parse_classification(result.content, text)
            except Exception:
                pass

        return ClassificationResult(
            task_type=TaskType.GENERAL,
            confidence=0.3,
            reasoning="All classifiers (Groq, Gemini, NVIDIA NIM, Ollama) failed/unavailable — defaulting to general.",
            raw_input=text,
        )

    def _parse_classification(self, response: str, original_input: str) -> ClassificationResult:
        """
        Parse the JSON response from the classifier model.

        Handles edge cases like markdown-wrapped JSON, extra text, etc.
        """
        try:
            from .utils.json_utils import extract_json
            data = extract_json(response)

            # Map the task type string to enum
            task_type_str = data.get("task_type", "general").lower()
            try:
                task_type = TaskType(task_type_str)
            except ValueError:
                task_type = TaskType.GENERAL

            confidence = float(data.get("confidence", 0.5))
            confidence = max(0.0, min(1.0, confidence))  # Clamp to [0, 1]

            reasoning = data.get("reasoning", "Classified by AI.")

            return ClassificationResult(
                task_type=task_type,
                confidence=confidence,
                reasoning=reasoning,
                raw_input=original_input,
            )

        except (json.JSONDecodeError, ValueError, KeyError):
            return ClassificationResult(
                task_type=TaskType.GENERAL,
                confidence=0.4,
                reasoning="Could not parse classifier response — defaulting to general.",
                raw_input=original_input,
            )
