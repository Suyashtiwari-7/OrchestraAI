"""
OrchestraAI — STT Engine (Speech-to-Text)
==========================================
Real-time speech transcription using Faster-Whisper with Silero VAD.
Streams audio from the microphone and returns transcribed text segments.

Dependencies:
    faster-whisper>=1.0.0
    sounddevice>=0.4.6
"""

import logging
import threading
import queue
import numpy as np
from typing import Callable, Optional

logger = logging.getLogger("orchestra.voice.stt")

# Lazy imports to avoid crash if dependencies missing
_faster_whisper = None
_sounddevice = None


def _ensure_imports() -> bool:
    """Lazy-load sounddevice and optional faster-whisper."""
    global _faster_whisper, _sounddevice
    if _sounddevice is None:
        try:
            import sounddevice
            _sounddevice = sounddevice
        except ImportError:
            logger.warning("sounddevice not installed. STT disabled.")
            return False
    if _faster_whisper is None:
        try:
            import faster_whisper
            _faster_whisper = faster_whisper
        except ImportError:
            pass  # Groq Whisper will be primary
    return True


class STTEngine:
    """
    Real-time Speech-to-Text engine using Faster-Whisper.

    Uses Voice Activity Detection (VAD) to detect speech boundaries
    without requiring push-to-talk. Transcribes spoken audio into text
    segments that are delivered via callback.
    """

    # Audio parameters
    SAMPLE_RATE = 16000     # 16kHz mono for Whisper
    CHUNK_DURATION = 0.5    # 500ms audio chunks
    SILENCE_TIMEOUT = 1.5   # Seconds of silence before considering speech done

    def __init__(
        self,
        model_size: str = "base",
        on_transcript: Optional[Callable[[str], None]] = None,
        on_partial: Optional[Callable[[str], None]] = None,
    ):
        """
        Args:
            model_size: Faster-Whisper model size ('tiny', 'base', 'small', 'medium').
            on_transcript: Called with final transcribed text when speech segment ends.
            on_partial: Called with partial transcription updates during speech.
        """
        self.model_size = model_size
        self.on_transcript = on_transcript
        self.on_partial = on_partial
        self._model = None
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._audio_queue: queue.Queue = queue.Queue()
        self.speech_threshold = 0.015
        self._ambient_samples = []
        self._calibrating = True

    def start(self):
        """Start listening to the microphone for speech."""
        if not _ensure_imports():
            logger.error("Cannot start STT: missing dependencies.")
            return

        if self._running:
            return

        # Load local Faster-Whisper model on first use ONLY if Groq is not available
        from orchestra.config import settings
        if not settings.groq_api_key and self._model is None and _faster_whisper:
            logger.info(f"[*] Loading local Faster-Whisper model: {self.model_size}")
            self._model = _faster_whisper.WhisperModel(
                self.model_size,
                device="cpu",
                compute_type="int8",
            )
            logger.info("[+] Faster-Whisper model loaded.")

        self._running = True
        self._thread = threading.Thread(target=self._listen_loop, daemon=True)
        self._thread.start()
        logger.info("[*] STT engine started — listening for speech (Groq Cloud Whisper enabled)." if settings.groq_api_key else "[*] STT engine started — listening for speech (Local Whisper).")

    def stop(self):
        """Stop listening."""
        self._running = False
        if self._thread:
            self._thread.join(timeout=3.0)
            self._thread = None
        logger.info("[*] STT engine stopped.")

    def _listen_loop(self):
        """Main loop: capture audio, detect speech, transcribe."""
        chunk_samples = int(self.SAMPLE_RATE * self.CHUNK_DURATION)
        audio_buffer = []
        silence_chunks = 0
        max_silence_chunks = int(self.SILENCE_TIMEOUT / self.CHUNK_DURATION)
        is_speaking = False

        def audio_callback(indata, frames, time_info, status):
            """Sounddevice callback — pushes audio chunks to queue."""
            if status:
                logger.debug(f"Audio status: {status}")
            self._audio_queue.put(indata.copy())

        try:
            with _sounddevice.InputStream(
                samplerate=self.SAMPLE_RATE,
                channels=1,
                dtype="float32",
                blocksize=chunk_samples,
                callback=audio_callback,
            ):
                while self._running:
                    try:
                        chunk = self._audio_queue.get(timeout=1.0)
                    except queue.Empty:
                        continue

                    # Dynamic ambient noise calibration
                    energy = float(np.sqrt(np.mean(chunk ** 2)))
                    if self._calibrating:
                        self._ambient_samples.append(energy)
                        if len(self._ambient_samples) >= 3:
                            avg_ambient = float(np.mean(self._ambient_samples))
                            self.speech_threshold = max(0.012, avg_ambient * 2.2)
                            self._calibrating = False
                            logger.info(f"[STT] Ambient noise calibrated: {avg_ambient:.4f}, dynamic speech threshold: {self.speech_threshold:.4f}")
                        continue

                    if energy > self.speech_threshold:
                        is_speaking = True
                        silence_chunks = 0
                        audio_buffer.append(chunk)
                    elif is_speaking:
                        silence_chunks += 1
                        audio_buffer.append(chunk)

                        if silence_chunks >= max_silence_chunks:
                            # Speech segment ended — transcribe the buffer
                            self._transcribe_buffer(audio_buffer)
                            audio_buffer = []
                            is_speaking = False
                            silence_chunks = 0

        except Exception as e:
            logger.error(f"[!] STT listen loop error: {e}")

    def _transcribe_buffer(self, audio_chunks: list):
        """Concatenate audio chunks and run Groq Whisper (cloud ultra-fast) or Faster-Whisper (local fallback)."""
        if not audio_chunks:
            return

        import io
        import wave
        from orchestra.config import settings

        # Concatenate all chunks into a single numpy array
        audio = np.concatenate(audio_chunks, axis=0).flatten()

        # 1. Try Groq Cloud Whisper (sub-250ms latency, zero local CPU load)
        if settings.groq_api_key:
            try:
                from groq import Groq
                int_data = (np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16)
                buf = io.BytesIO()
                with wave.open(buf, "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(self.SAMPLE_RATE)
                    wf.writeframes(int_data.tobytes())
                buf.seek(0)

                client = Groq(api_key=settings.groq_api_key)
                transcription = client.audio.transcriptions.create(
                    file=("audio.wav", buf.getvalue()),
                    model="whisper-large-v3-turbo",
                    response_format="text",
                    language="en",
                )
                text = str(transcription).strip()
                if text and self.on_transcript:
                    logger.info(f"[STT:Groq] Transcribed: {text}")
                    self.on_transcript(text)
                    return
            except Exception as e:
                logger.warning(f"[STT] Groq Whisper cloud fallback: {e}")

        # 2. Local fallback via Faster-Whisper (if loaded)
        if self._model:
            try:
                segments, info = self._model.transcribe(
                    audio,
                    beam_size=3,
                    language="en",
                    vad_filter=True,
                )

                full_text = "".join(segment.text for segment in segments).strip()
                if full_text and self.on_transcript:
                    logger.info(f"[STT:Local] Transcribed: {full_text}")
                    self.on_transcript(full_text)

            except Exception as e:
                logger.error(f"[!] Local transcription error: {e}")
