"""
OrchestraAI — Live Voice Session Manager
==========================================
Orchestrates the voice loop (STT -> LLM -> TTS) with wake-word gating,
push-to-talk capture, multi-turn continuation, and speech interruption.
"""

import re
import time
import logging
import threading
from enum import Enum
from typing import Callable, Optional

from .stt_engine import STTEngine
from .tts_engine import TTSEngine

logger = logging.getLogger("orchestra.voice.live_session")


class VoiceState(Enum):
    """State machine for the voice session."""
    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    SPEAKING = "speaking"


class LiveVoiceSession:
    """Manages real-time bidirectional voice conversation with DARKI."""

    CONTINUED_CONVERSATION_WINDOW = 8.0
    WAKE_PHRASES = [
        "hey darki", "hey darky", "hey darkee", "hey darkey",
        "darki", "darky", "darkee", "darkey",
        "yo darki", "yo darky", "ok darki", "ok darky",
        "hey jarvis", "jarvis", "hey aiko", "aiko",
    ]

    def __init__(
        self,
        on_command: Callable[[str], str],
        on_state_change: Optional[Callable[[VoiceState], None]] = None,
        stt_model_size: str = "base",
        tts_voice: str = "af_heart",
        edge_voice: str = "en-US-GuyNeural",
        on_error: Optional[Callable[[str], None]] = None,
        on_ptt_empty: Optional[Callable[[], None]] = None,
        on_transcribing: Optional[Callable[[bool], None]] = None,
    ):
        self.on_command = on_command
        self.on_state_change = on_state_change
        self.on_error = on_error
        self.on_ptt_empty = on_ptt_empty
        self.on_transcribing = on_transcribing
        self._state = VoiceState.IDLE
        self._lock = threading.Lock()
        self._last_wake_time: float = 0.0
        self._hotkey_timer: Optional[threading.Timer] = None
        self._post_speak_timer: Optional[threading.Timer] = None
        self._ptt_watchdog_timer: Optional[threading.Timer] = None
        self._active_character_name: str = "DARKI"
        self._custom_wake_phrases: list[str] = list(self.WAKE_PHRASES)
        self._ptt_active: bool = False
        self._ptt_pending_transcript: bool = False

        self.stt = STTEngine(
            model_size=stt_model_size,
            on_transcript=self._handle_transcript,
            on_error=self._on_stt_error,
        )
        self.tts = TTSEngine(
            voice_name=tts_voice,
            edge_voice=edge_voice,
            on_speaking_start=lambda: self._set_state(VoiceState.SPEAKING),
            on_speaking_end=self._on_speaking_finished,
        )

    def _on_speaking_finished(self):
        if getattr(self.stt, "_running", False):
            self._last_wake_time = time.time()
            self._set_state(VoiceState.LISTENING)
            self._start_timer("_post_speak_timer", self.CONTINUED_CONVERSATION_WINDOW, self._on_post_speak_timeout)
        else:
            self._set_state(VoiceState.IDLE)

    def _on_stt_error(self, message: str):
        """Reset voice state cleanly and forward audio hardware errors when mic capture fails."""
        logger.warning(f"[Voice] STT error: {message}")
        self._ptt_active = False
        self._ptt_pending_transcript = False
        self._emit_transcribing(False)
        self._cancel_timers()
        self._set_state(VoiceState.IDLE)
        if self.on_error:
            try:
                self.on_error(message)
            except Exception:
                pass

    def _cancel_timers(self, *names: str):
        for name in names or ("_hotkey_timer", "_post_speak_timer", "_ptt_watchdog_timer"):
            timer = getattr(self, name, None)
            if timer:
                timer.cancel()
                setattr(self, name, None)

    def _start_timer(self, name: str, delay: float, fn: Callable[[], None]):
        self._cancel_timers(name)
        timer = threading.Timer(delay, fn)
        timer.daemon = True
        setattr(self, name, timer)
        timer.start()

    def _on_post_speak_timeout(self):
        if self._state != VoiceState.LISTENING or self._ptt_active:
            return
        elapsed = time.time() - self._last_wake_time
        if elapsed >= self.CONTINUED_CONVERSATION_WINDOW:
            logger.info("[Voice] Multi-turn conversation window elapsed. Returning to IDLE.")
            self.stop()
        else:
            remaining = max(0.25, self.CONTINUED_CONVERSATION_WINDOW - elapsed)
            self._start_timer("_post_speak_timer", remaining, self._on_post_speak_timeout)

    def update_character(
        self,
        name: Optional[str] = None,
        wake_phrases: Optional[list[str]] = None,
        kokoro_voice: Optional[str] = None,
        edge_voice: Optional[str] = None,
    ):
        """Hot-swap character voice and wake phrases without restarting voice session."""
        if name:
            self._active_character_name = name
        merged = list(self.WAKE_PHRASES)
        for p in (wake_phrases or []):
            clean = str(p).lower().strip()
            if clean and clean not in merged:
                merged.insert(0, clean)
        self._custom_wake_phrases = merged
        self.tts.set_voice(voice_name=kokoro_voice, edge_voice=edge_voice)

    @property
    def state(self) -> VoiceState:
        return self._state

    @property
    def is_active(self) -> bool:
        return self._state != VoiceState.IDLE

    def trigger_hotkey_listen(self, timeout: float = 8.0):
        """Activate listening on hotkey/click and auto-sleep after timeout of silence."""
        logger.info("[Voice] Hotkey / click voice trigger activated.")
        self._last_wake_time = time.time()
        if self._state != VoiceState.LISTENING:
            self.start()

        def _timeout_check():
            if self._state != VoiceState.LISTENING or self._ptt_active:
                return
            elapsed = time.time() - self._last_wake_time
            if elapsed >= timeout:
                logger.info("[Voice] Hotkey listening window timed out with silence. Returning to IDLE.")
                self.stop()
            else:
                remaining = max(0.25, timeout - elapsed)
                self._start_timer("_hotkey_timer", remaining, _timeout_check)

        self._start_timer("_hotkey_timer", timeout, _timeout_check)

    def start_push_to_talk(self):
        """Begin Push-to-Talk capture immediately without wake word gating."""
        logger.info("[Voice] Push-to-Talk pressed — starting instant audio capture.")
        self._cancel_timers()
        self.tts.interrupt()
        self._ptt_active = True
        self._ptt_pending_transcript = True
        self._last_wake_time = time.time()
        self._set_state(VoiceState.LISTENING)
        self.stt.start(ptt_mode=True)

    def _emit_transcribing(self, active: bool) -> None:
        if self.on_transcribing:
            try:
                self.on_transcribing(bool(active))
            except Exception:
                pass

    def stop_push_to_talk(self):
        """Release Push-to-Talk, flush buffered audio, and start watchdog."""
        if not self._ptt_active:
            return
        logger.info("[Voice] Push-to-Talk released — flushing & transcribing.")
        self._ptt_active = False
        self._emit_transcribing(True)

        def _watchdog():
            if self._ptt_pending_transcript and not self._ptt_active:
                self._ptt_pending_transcript = False
                self._emit_transcribing(False)
                if self._state == VoiceState.LISTENING:
                    self._set_state(VoiceState.IDLE)
                if self.on_ptt_empty:
                    try:
                        self.on_ptt_empty()
                    except Exception:
                        pass

        self._start_timer("_ptt_watchdog_timer", 12.0, _watchdog)
        self.stt.stop_ptt(on_empty=self._on_ptt_empty)

    def _on_ptt_empty(self):
        """Reset to IDLE when Push-to-Talk released with silence or ultra-short tap."""
        self._ptt_pending_transcript = False
        self._cancel_timers("_ptt_watchdog_timer")
        self._emit_transcribing(False)
        if self._state == VoiceState.LISTENING:
            self._set_state(VoiceState.IDLE)
        if self.on_ptt_empty:
            try:
                self.on_ptt_empty()
            except Exception:
                pass

    def start(self):
        """Start the live voice session."""
        logger.info("[*] Starting live voice session...")
        self._set_state(VoiceState.LISTENING)
        self.stt.start()

    def stop(self):
        """Stop the live voice session."""
        logger.info("[*] Stopping live voice session...")
        self._ptt_active = False
        self._ptt_pending_transcript = False
        self._cancel_timers()
        self.stt.stop()
        self.tts.interrupt()
        self._set_state(VoiceState.IDLE)

    def _set_state(self, new_state: VoiceState):
        with self._lock:
            old_state = self._state
            self._state = new_state

        if old_state != new_state:
            logger.info(f"[Voice] State: {old_state.value} → {new_state.value}")
            if self.on_state_change:
                try:
                    self.on_state_change(new_state)
                except Exception as e:
                    logger.error(f"[!] State change callback error: {e}")

    def _extract_wake_command(self, text: str) -> tuple[bool, str]:
        """Check if speech contains a whole-word wake phrase and return (is_wake, command_text)."""
        lower = text.lower().strip()
        phrases = getattr(self, "_custom_wake_phrases", None) or self.WAKE_PHRASES

        for phrase in phrases:
            if lower in (phrase, f"{phrase}."):
                return True, ""
            if lower.startswith(f"{phrase} ") or lower.startswith(f"{phrase},"):
                return True, text[len(phrase):].strip(" ,.:!?")
            match = re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", lower)
            if match:
                return True, text[match.end():].strip(" ,.:!?")
        return False, text

    def _dispatch_command_async(self, command: str, was_wake_word: bool):
        threading.Thread(target=self._process_command, args=(command, was_wake_word), daemon=True).start()

    def _idle_or_listening_state(self) -> VoiceState:
        return VoiceState.LISTENING if getattr(self.stt, "_running", False) else VoiceState.IDLE

    def _handle_transcript(self, text: str):
        """Gate incoming transcripts by Push-to-Talk, wake phrase, or active multi-turn window."""
        if not text or len(text.strip()) < 2:
            return
        logger.info(f"[Voice] Transcribed: '{text}'")
        if self.tts.is_speaking:
            logger.info("[Voice] Interrupting speech — user started talking.")
            self.tts.interrupt()

        if getattr(self, "_ptt_pending_transcript", False):
            self._ptt_pending_transcript = False
            self._cancel_timers("_ptt_watchdog_timer")
            self._emit_transcribing(False)
            logger.info(f"[Voice] Push-to-Talk direct command: '{text}'")
            self._last_wake_time = time.time()
            self._dispatch_command_async(text, False)
            return

        is_wake, command = self._extract_wake_command(text)
        now = time.time()
        in_active_window = (now - self._last_wake_time) <= self.CONTINUED_CONVERSATION_WINDOW

        if is_wake:
            logger.info(f"[Voice] WAKE WORD DETECTED! Command: '{command}'")
            self._last_wake_time = now
            self._dispatch_command_async(command, True)
        elif in_active_window and len(text.split()) >= 1:
            logger.info(f"[Voice] Multi-turn follow-up detected: '{text}'")
            self._last_wake_time = now
            self._dispatch_command_async(text, False)
        else:
            logger.debug(f"[Voice] Ignored ambient audio (Wake word required): '{text}'")

    def _process_command(self, command: str, was_wake_word: bool = False):
        """Process a transcribed command through the LLM and speak the response."""
        self._set_state(VoiceState.THINKING)
        try:
            if was_wake_word and not command:
                try:
                    from ..config import settings
                    u_name = getattr(settings, "user_name", None) or "Suyash"
                except Exception:
                    u_name = "Suyash"
                c_name = getattr(self, "_active_character_name", "DARKI") or "DARKI"
                greeting = f"At your service, {u_name}." if "jarvis" in c_name.lower() else f"Yes {u_name}? {c_name} is listening!"
                self.tts.speak_text(greeting)
                self._set_state(VoiceState.LISTENING)
                return

            response_text = self.on_command(command)
            if response_text:
                self.tts.speak_text(response_text)
            else:
                self._set_state(self._idle_or_listening_state())
        except Exception as e:
            logger.error(f"[!] Voice command processing error: {e}")
            self._set_state(self._idle_or_listening_state())
