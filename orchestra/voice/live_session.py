"""
OrchestraAI — Live Voice Session Manager
==========================================
Orchestrates the full-duplex voice loop:
    1. VAD detects user speaking → Faster-Whisper transcribes
    2. Transcribed text → sent to LLM router
    3. LLM response → streamed sentence-by-sentence to TTS → audio plays

Supports interruption: if user speaks while DARKI is talking,
audio playback stops instantly and DARKI listens to the new input.
"""

import time
import logging
import threading
from typing import Callable, Optional
from enum import Enum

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
    """
    Manages real-time bidirectional voice conversation with DARKI.

    Architecture:
        Microphone → STT (Faster-Whisper) → LLM Router → TTS (Kokoro-82M) → Speaker

    The session handles:
    - Strict wake word gating ("Hey DARKI" / "DARKI" like Google Assistant)
    - Multi-turn conversation continuation window
    - Dynamic ambient noise calibration
    - Interruption handling (user speaks → DARKI stops talking → listens)
    - State management (idle / listening / thinking / speaking)
    """

    CONTINUED_CONVERSATION_WINDOW = 8.0  # seconds

    def __init__(
        self,
        on_command: Callable[[str], str],
        on_state_change: Optional[Callable[[VoiceState], None]] = None,
        stt_model_size: str = "base",
        tts_voice: str = "af_heart",
        edge_voice: str = "en-US-GuyNeural",
    ):
        """
        Args:
            on_command: Callback that takes user speech text and returns DARKI's
                        text response. This is the LLM processing function.
            on_state_change: Called when voice state changes (for UI updates).
            stt_model_size: Faster-Whisper model size.
            tts_voice: Kokoro-82M voice name.
            edge_voice: Edge-TTS fallback voice name.
        """
        self.on_command = on_command
        self.on_state_change = on_state_change
        self._state = VoiceState.IDLE
        self._lock = threading.Lock()
        self._last_wake_time: float = 0.0
        self._hotkey_timer: Optional[threading.Timer] = None
        self._post_speak_timer: Optional[threading.Timer] = None

        def _on_speaking_finished():
            self._last_wake_time = time.time()
            self._set_state(VoiceState.LISTENING)
            if self._post_speak_timer:
                self._post_speak_timer.cancel()
            def _post_timeout():
                if self._state == VoiceState.LISTENING and (time.time() - self._last_wake_time) >= self.CONTINUED_CONVERSATION_WINDOW:
                    logger.info("[Voice] Multi-turn conversation window elapsed. Returning to IDLE.")
                    self.stop()
            self._post_speak_timer = threading.Timer(self.CONTINUED_CONVERSATION_WINDOW, _post_timeout)
            self._post_speak_timer.daemon = True
            self._post_speak_timer.start()

        # Initialize engines
        self.stt = STTEngine(
            model_size=stt_model_size,
            on_transcript=self._handle_transcript,
        )
        self.tts = TTSEngine(
            voice_name=tts_voice,
            edge_voice=edge_voice,
            on_speaking_start=lambda: self._set_state(VoiceState.SPEAKING),
            on_speaking_end=_on_speaking_finished,
        )

    @property
    def state(self) -> VoiceState:
        return self._state

    @property
    def is_active(self) -> bool:
        return self._state != VoiceState.IDLE

    def trigger_hotkey_listen(self, timeout: float = 8.0):
        """
        Triggered on hotkey (Alt+Space) or widget click.
        Wakes up STT, transitions state to LISTENING, and auto-sleeps after timeout
        if no speech is captured. Saves 0% background CPU and eliminates false wakeups.
        """
        logger.info("[Voice] Hotkey / click voice trigger activated.")
        self._last_wake_time = time.time()
        if self._state != VoiceState.LISTENING:
            self.start()

        if self._hotkey_timer:
            self._hotkey_timer.cancel()

        def _timeout_check():
            now = time.time()
            if self._state == VoiceState.LISTENING and (now - self._last_wake_time) >= timeout:
                logger.info("[Voice] Hotkey listening window timed out with silence. Returning to IDLE.")
                self.stop()

        self._hotkey_timer = threading.Timer(timeout, _timeout_check)
        self._hotkey_timer.daemon = True
        self._hotkey_timer.start()

    def start(self):
        """Start the live voice session — begin listening."""
        logger.info("[*] Starting live voice session...")
        self._set_state(VoiceState.LISTENING)
        self.stt.start()

    def stop(self):
        """Stop the live voice session."""
        logger.info("[*] Stopping live voice session...")
        if self._hotkey_timer:
            self._hotkey_timer.cancel()
            self._hotkey_timer = None
        if self._post_speak_timer:
            self._post_speak_timer.cancel()
            self._post_speak_timer = None
        self.stt.stop()
        self.tts.interrupt()
        self._set_state(VoiceState.IDLE)

    def _set_state(self, new_state: VoiceState):
        """Update state and notify UI."""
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

    # Supported wake word variations
    WAKE_PHRASES = [
        "hey darki", "hey darky", "hey darkee", "hey darkey",
        "darki", "darky", "darkee", "darkey",
        "yo darki", "yo darky", "ok darki", "ok darky",
        "jarvis"
    ]

    def _extract_wake_command(self, text: str) -> tuple[bool, str]:
        """
        Check if speech contains a wake word.
        Returns (is_wake, command_text).
        """
        lower = text.lower().strip()

        # Check exact wake words
        for phrase in self.WAKE_PHRASES:
            if lower == phrase or lower == f"{phrase}.":
                return True, ""  # Just wake word, no extra command

            if lower.startswith(f"{phrase} ") or lower.startswith(f"{phrase},"):
                cmd = text[len(phrase):].strip(" ,.:!?")
                return True, cmd

            # Also detect if wake word is mentioned inside sentence
            if phrase in lower:
                idx = lower.find(phrase)
                cmd = text[idx + len(phrase):].strip(" ,.:!?")
                return True, cmd

        return False, text

    def _handle_transcript(self, text: str):
        """
        Called by STT when a speech segment is transcribed.
        Interrupts any ongoing TTS and strictly gates activation on wake word,
        with an 8-second multi-turn conversation window following prior responses.
        """
        if not text or len(text.strip()) < 2:
            return

        logger.info(f"[Voice] Transcribed: '{text}'")

        # If DARKI is currently speaking, interrupt it
        if self.tts.is_speaking:
            logger.info("[Voice] Interrupting DARKI's speech — user started talking.")
            self.tts.interrupt()

        is_wake, command = self._extract_wake_command(text)
        now = time.time()
        in_active_window = (now - self._last_wake_time) <= self.CONTINUED_CONVERSATION_WINDOW

        # 1. Wake word detected ("DARKI" / "Hey DARKI")
        if is_wake:
            logger.info(f"[Voice] WAKE WORD DETECTED! Command: '{command}'")
            self._last_wake_time = now
            thread = threading.Thread(
                target=self._process_command,
                args=(command, True),
                daemon=True,
            )
            thread.start()
        # 2. Multi-turn continuation (user responding to DARKI within 8s)
        elif in_active_window and len(text.split()) >= 1:
            logger.info(f"[Voice] Multi-turn follow-up detected: '{text}'")
            self._last_wake_time = now
            thread = threading.Thread(
                target=self._process_command,
                args=(text, False),
                daemon=True,
            )
            thread.start()
        # 3. Ambient conversation without wake word -> completely ignored
        else:
            logger.debug(f"[Voice] Ignored ambient audio (Wake word 'DARKI' required): '{text}'")

    def _process_command(self, command: str, was_wake_word: bool = False):
        """Process a transcribed command through the LLM and speak the response."""
        self._set_state(VoiceState.THINKING)

        try:
            # If user only said "Hey DARKI" without a command, acknowledge warmly
            if was_wake_word and not command:
                greeting = "Yes Suyash? I'm listening!"
                self.tts.speak_text(greeting)
                self._set_state(VoiceState.LISTENING)
                return

            # Send actual command to LLM
            response_text = self.on_command(command)

            if response_text:
                self.tts.speak_text(response_text)
            else:
                self._set_state(VoiceState.LISTENING)

        except Exception as e:
            logger.error(f"[!] Voice command processing error: {e}")
            self._set_state(VoiceState.LISTENING)
