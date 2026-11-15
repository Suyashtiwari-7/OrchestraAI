"""
OrchestraAI — TTS Engine (Text-to-Speech)
==========================================
Streaming text-to-speech with sentence-level chunking:
Edge-TTS (primary neural) -> Kokoro-82M -> Windows SAPI (pyttsx3).
"""

import io
import os
import re
import time
import ctypes
import asyncio
import logging
import tempfile
import threading
from typing import Optional, Callable

logger = logging.getLogger("orchestra.voice.tts")

_kokoro = None
_edge_tts = None
_sounddevice = None
_soundfile = None


def _ensure_kokoro() -> bool:
    global _kokoro
    if _kokoro is None:
        try:
            import kokoro_onnx
            _kokoro = kokoro_onnx
        except ImportError:
            logger.debug("kokoro-onnx not installed. Will fall back.")
            return False
    return True


def _ensure_edge_tts() -> bool:
    global _edge_tts
    if _edge_tts is None:
        try:
            import edge_tts
            _edge_tts = edge_tts
        except ImportError:
            logger.warning("edge-tts not installed.")
            return False
    return True


def _ensure_audio() -> bool:
    global _sounddevice, _soundfile
    if _sounddevice is None:
        try:
            import sounddevice
            _sounddevice = sounddevice
        except ImportError:
            return False
    if _soundfile is None:
        try:
            import soundfile
            _soundfile = soundfile
        except ImportError:
            pass
    return True


def split_into_sentences(text: str) -> list[str]:
    """Split text into sentences for streaming TTS."""
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s.strip()]


class TTSEngine:
    """Streaming Text-to-Speech engine with sentence-level chunking and interruption."""

    def __init__(
        self,
        voice_name: str = "af_heart",
        edge_voice: str = "en-US-GuyNeural",
        on_speaking_start: Optional[Callable[[], None]] = None,
        on_speaking_end: Optional[Callable[[], None]] = None,
    ):
        self.voice_name = voice_name
        self.edge_voice = edge_voice
        self.on_speaking_start = on_speaking_start
        self.on_speaking_end = on_speaking_end
        self._kokoro_model = None
        self._interrupted = False
        self._speaking = False
        self._active_mci_alias: Optional[str] = None
        self._lock = threading.Lock()

    @property
    def is_speaking(self) -> bool:
        return self._speaking

    def set_voice(self, voice_name: Optional[str] = None, edge_voice: Optional[str] = None):
        """Hot-swap active Kokoro and Edge-TTS voices when switching characters."""
        with self._lock:
            if voice_name:
                self.voice_name = voice_name
            if edge_voice:
                self.edge_voice = edge_voice
        logger.info(f"[TTS] Updated active voice -> kokoro={self.voice_name}, edge={self.edge_voice}")

    def interrupt(self):
        """Stop current speech immediately (sounddevice and Windows MCI)."""
        self._interrupted = True
        if _sounddevice:
            try:
                _sounddevice.stop()
            except Exception:
                pass
        with self._lock:
            alias = self._active_mci_alias
        if alias and os.name == "nt":
            try:
                ctypes.windll.winmm.mciSendStringW(f"stop {alias}", None, 0, None)
                ctypes.windll.winmm.mciSendStringW(f"close {alias}", None, 0, None)
            except Exception:
                pass

    def speak_text(self, text: str):
        """Speak the given text sentence-by-sentence, checking for interruption."""
        sentences = split_into_sentences(text)
        if not sentences:
            return

        self._interrupted = False
        self._speaking = True
        if self.on_speaking_start:
            self.on_speaking_start()

        try:
            for sentence in sentences:
                if self._interrupted:
                    logger.info("[TTS] Interrupted — stopping speech.")
                    break
                self._speak_sentence(sentence)
        finally:
            self._speaking = False
            if self.on_speaking_end:
                self.on_speaking_end()

    def speak_text_async(self, text: str):
        """Speak text in a background thread."""
        threading.Thread(target=self.speak_text, args=(text,), daemon=True).start()

    def _speak_sentence(self, sentence: str):
        if _ensure_edge_tts():
            try:
                self._speak_with_edge_tts(sentence)
                return
            except Exception as e:
                logger.debug(f"[TTS] Edge-TTS failed, trying fallback: {e}")

        if _ensure_kokoro():
            try:
                self._speak_with_kokoro(sentence)
                return
            except Exception as e:
                logger.debug(f"[TTS] Kokoro TTS failed: {e}")

        try:
            import pyttsx3
            engine = pyttsx3.init()
            engine.say(sentence)
            engine.runAndWait()
            return
        except Exception as e:
            logger.error(f"[TTS] Native offline speech fallback failed: {e}")

    def _speak_with_kokoro(self, text: str):
        if not _ensure_audio():
            raise RuntimeError("sounddevice unavailable for Kokoro playback")
        if self._kokoro_model is None:
            logger.info("[*] Loading Kokoro-82M TTS model...")
            self._kokoro_model = _kokoro.Kokoro("kokoro-v1.0.onnx", "voices-v1.0.bin")

        samples, sample_rate = self._kokoro_model.create(text, voice=self.voice_name, speed=1.0)
        if self._interrupted:
            return
        _sounddevice.play(samples, samplerate=sample_rate)
        _sounddevice.wait()

    def _play_mp3_win_mci(self, audio_data: bytes):
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
            tmp.write(audio_data)
            tmp_path = tmp.name

        alias = f"mp3_{os.getpid()}_{int(time.time() * 1000)}"
        with self._lock:
            self._active_mci_alias = alias
        try:
            ctypes.windll.winmm.mciSendStringW(f'open "{tmp_path}" type mpegvideo alias {alias}', None, 0, None)
            ctypes.windll.winmm.mciSendStringW(f"play {alias} wait", None, 0, None)
        finally:
            try:
                ctypes.windll.winmm.mciSendStringW(f"close {alias}", None, 0, None)
            except Exception:
                pass
            with self._lock:
                if self._active_mci_alias == alias:
                    self._active_mci_alias = None
            try:
                os.remove(tmp_path)
            except Exception:
                pass

    def _speak_with_edge_tts(self, text: str):
        """Generate and play MP3 audio via Edge-TTS without requiring sounddevice on Windows."""
        loop = asyncio.new_event_loop()
        try:
            audio_data = loop.run_until_complete(self._edge_tts_generate(text))
        finally:
            loop.close()

        if self._interrupted:
            return
        if not audio_data:
            raise RuntimeError("Edge-TTS returned empty audio")

        if _ensure_audio() and _soundfile and _sounddevice:
            data, sr = _soundfile.read(io.BytesIO(audio_data))
            _sounddevice.play(data, samplerate=sr)
            _sounddevice.wait()
        elif os.name == "nt":
            self._play_mp3_win_mci(audio_data)
        else:
            raise RuntimeError("No audio output backend available for Edge-TTS")

    async def _edge_tts_generate(self, text: str) -> Optional[bytes]:
        try:
            communicate = _edge_tts.Communicate(text, self.edge_voice)
            chunks = [chunk["data"] async for chunk in communicate.stream() if chunk["type"] == "audio"]
            return b"".join(chunks) if chunks else None
        except Exception as e:
            logger.error(f"[TTS] Edge-TTS generation error: {e}")
            return None
