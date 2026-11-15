"""
OrchestraAI — STT Engine (Speech-to-Text)
==========================================
Real-time speech transcription using Faster-Whisper with Silero VAD.
Streams audio from the microphone and returns transcribed text segments.

Dependencies:
    faster-whisper>=1.0.0
    sounddevice>=0.4.6
"""

from collections import deque
import io
import logging
import re
import threading
import time
import queue
import wave
import numpy as np
from typing import Any, Callable, Dict, Optional

logger = logging.getLogger("orchestra.voice.stt")

# Lazy imports to avoid crash if dependencies missing
_faster_whisper = None
_sounddevice = None

_SILENCE_ARTIFACT_RE = re.compile(
    r"^(?:\[[^\]]+\]|\([^\)]+\)|♪+|\s*[.,!?;:\-–—]+\s*)$"
)


def resample_audio(audio: np.ndarray, orig_sr: int, target_sr: int = 16000) -> np.ndarray:
    """Resample 1D float32 audio linearly when hardware rate differs from 16kHz."""
    arr = np.asarray(audio, dtype=np.float32).flatten()
    if arr.size == 0 or not orig_sr or orig_sr == target_sr:
        return arr
    new_len = max(1, int(round(arr.size * float(target_sr) / float(orig_sr))))
    old_idx = np.linspace(0.0, arr.size - 1, num=arr.size, dtype=np.float32)
    new_idx = np.linspace(0.0, arr.size - 1, num=new_len, dtype=np.float32)
    return np.interp(new_idx, old_idx, arr).astype(np.float32)


def normalize_speech_audio(audio: np.ndarray) -> np.ndarray:
    """Remove DC offset and gently boost low-level speech without amplifying dead silence."""
    arr = np.asarray(audio, dtype=np.float32).flatten()
    if arr.size == 0:
        return arr
    arr = arr - float(np.mean(arr))
    peak = float(np.max(np.abs(arr)))
    if 0.0018 <= peak < 0.25:
        gain = min(8.0, 0.35 / peak)
        arr = np.clip(arr * gain, -1.0, 1.0).astype(np.float32)
    return arr


def encode_wav_bytes(audio: np.ndarray, sample_rate: int = 16000) -> bytes:
    """Encode 1D float32 [-1, 1] audio into mono 16-bit PCM WAV bytes."""
    arr = np.asarray(audio, dtype=np.float32).flatten()
    int_data = (np.clip(arr, -1.0, 1.0) * 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(int_data.tobytes())
    return buf.getvalue()


def decode_wav_bytes(wav_bytes: bytes) -> tuple[np.ndarray, int]:
    """Decode PCM WAV bytes into mono float32 [-1, 1] numpy array and sample rate."""
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        sample_rate = wf.getframerate()
        frames = wf.readframes(wf.getnframes())

    if sampwidth == 1:
        data = (np.frombuffer(frames, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif sampwidth == 2:
        data = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    elif sampwidth == 4:
        data = np.frombuffer(frames, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"Unsupported WAV sample width: {sampwidth} bytes")

    if channels > 1 and data.size > 0:
        usable = (data.size // channels) * channels
        data = data[:usable].reshape(-1, channels).mean(axis=1)
    return data.astype(np.float32), int(sample_rate)


def _clean_transcript(text: Optional[str]) -> Optional[str]:
    """Normalize Whisper transcription text while preserving valid short utterances like 'hi'."""
    if text is None:
        return None
    cleaned = str(text).strip()
    if not cleaned or _SILENCE_ARTIFACT_RE.match(cleaned):
        return None
    return cleaned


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


def _resolve_groq_api_key() -> Optional[str]:
    """Resolve the active Groq API key from CustomKeysManager, config, or environment."""
    import os
    try:
        from ..api_keys_manager import custom_keys_manager
        for entry in getattr(custom_keys_manager, "_keys", []):
            if getattr(entry, "provider", "") == "groq" and getattr(entry, "is_active", True) and getattr(entry, "key", ""):
                return str(entry.key).strip()
    except Exception:
        pass
    try:
        from ..config import api_keys
        if getattr(api_keys, "groq", None):
            return str(api_keys.groq).strip()
    except Exception:
        pass
    env_key = os.getenv("GROQ_API_KEY", "").strip()
    return env_key or None


class STTEngine:
    """
    Real-time Speech-to-Text engine using Faster-Whisper.

    Uses Voice Activity Detection (VAD) to detect speech boundaries
    without requiring push-to-talk. Transcribes spoken audio into text
    segments that are delivered via callback.
    """

    # Audio parameters
    SAMPLE_RATE = 16000         # 16kHz mono for Whisper
    CHUNK_DURATION = 0.5        # 500ms audio chunks (VAD ambient mode)
    PTT_CHUNK_DURATION = 0.1    # 100ms low-latency chunks (Push-to-Talk mode)
    SILENCE_TIMEOUT = 1.5       # Seconds of silence before considering speech done

    def __init__(
        self,
        model_size: str = "base",
        on_transcript: Optional[Callable[[str], None]] = None,
        on_partial: Optional[Callable[[str], None]] = None,
        on_error: Optional[Callable[[str], None]] = None,
    ):
        """
        Args:
            model_size: Faster-Whisper model size ('tiny', 'base', 'small', 'medium').
            on_transcript: Called with final transcribed text when speech segment ends.
            on_partial: Called with partial transcription updates during speech.
            on_error: Called if microphone capture fails to start.
        """
        self.model_size = model_size
        self.on_transcript = on_transcript
        self.on_partial = on_partial
        self.on_error = on_error
        self._model = None
        self._model_lock = threading.Lock()
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._audio_queue: queue.Queue = queue.Queue()
        self.speech_threshold = 0.015
        self._ambient_samples = []
        self._calibrating = True
        self._ptt_mode = False
        self._flush_requested = threading.Event()
        self._stop_after_flush = threading.Event()
        self._empty_ptt_callback: Optional[Callable[[], None]] = None
        self._audio_level: float = 0.0
        self._audio_level_lock = threading.Lock()

    @property
    def current_audio_level(self) -> float:
        """Thread-safe normalized mic RMS energy (0.0 - 1.0) updated every chunk."""
        with self._audio_level_lock:
            return self._audio_level

    def _set_audio_level(self, rms: float) -> None:
        # Speech RMS typically ranges 0.005..0.18; map perceptually into 0..1
        norm = min(1.0, max(0.0, (rms - 0.002) / 0.10))
        with self._audio_level_lock:
            # Fast rise, smooth release
            if norm >= self._audio_level:
                self._audio_level = norm
            else:
                self._audio_level = self._audio_level * 0.55 + norm * 0.45

    def flush_and_transcribe(self):
        """Force immediate transcription of any buffered speech (for Push-to-Talk release)."""
        self._flush_requested.set()

    def stop_ptt(self, on_empty: Optional[Callable[[], None]] = None):
        """Flush Push-to-Talk audio buffer, transcribe immediately, and close mic stream."""
        self._empty_ptt_callback = on_empty
        if not self._running:
            if on_empty:
                try:
                    on_empty()
                except Exception:
                    pass
            return
        self._stop_after_flush.set()
        self._flush_requested.set()

    @staticmethod
    def _resolve_groq_api_key() -> Optional[str]:
        return _resolve_groq_api_key()

    def _ensure_local_model(self):
        """Lazy-load Faster-Whisper model once, preferring local cache for instant offline readiness."""
        with self._model_lock:
            if self._model is not None:
                return self._model
            if not _ensure_imports() or _faster_whisper is None:
                return None
            logger.info(f"[*] Loading local Faster-Whisper model: {self.model_size}")
            try:
                self._model = _faster_whisper.WhisperModel(
                    self.model_size,
                    device="cpu",
                    compute_type="int8",
                    local_files_only=True,
                )
            except Exception:
                self._model = _faster_whisper.WhisperModel(
                    self.model_size,
                    device="cpu",
                    compute_type="int8",
                )
            logger.info("[+] Faster-Whisper model loaded.")
            return self._model

    def start(self, ptt_mode: bool = False):
        """Start listening to the microphone for speech (VAD or instant Push-to-Talk)."""
        if not _ensure_imports():
            logger.error("Cannot start STT: missing dependencies.")
            if self.on_error:
                try:
                    self.on_error("Microphone dependencies (sounddevice) are not installed.")
                except Exception:
                    pass
            return

        if self._running:
            if self._ptt_mode == ptt_mode and not self._stop_after_flush.is_set():
                return
            self.stop()

        self._ptt_mode = ptt_mode
        self._flush_requested.clear()
        self._stop_after_flush.clear()
        self._empty_ptt_callback = None
        while not self._audio_queue.empty():
            try:
                self._audio_queue.get_nowait()
            except queue.Empty:
                break

        if ptt_mode:
            # Push-to-Talk captures immediately at t=0ms without waiting for ambient calibration
            self._calibrating = False
        else:
            self._calibrating = True
            self._ambient_samples = []

        groq_key = _resolve_groq_api_key()

        # Pre-load local Faster-Whisper model when Groq key is absent
        if not groq_key and self._model is None and _faster_whisper:
            self._ensure_local_model()

        self._running = True
        self._thread = threading.Thread(target=self._listen_loop, daemon=True)
        self._thread.start()
        mode_tag = "Push-to-Talk" if ptt_mode else "Wake/VAD"
        logger.info(
            f"[*] STT engine started ({mode_tag}) — {'Groq Cloud Whisper' if groq_key else 'Local Whisper'}."
        )

    def stop(self):
        """Stop listening cleanly without deadlocking if called from listen thread."""
        self._running = False
        self._stop_after_flush.set()
        if self._thread and self._thread.is_alive() and threading.current_thread() != self._thread:
            self._thread.join(timeout=3.0)
            self._thread = None
        logger.info("[*] STT engine stopped.")

    def _handle_flush(self, audio_buffer: list, ptt_mode: bool) -> None:
        self._flush_requested.clear()
        if ptt_mode:
            time.sleep(0.08)
        while not self._audio_queue.empty():
            try:
                audio_buffer.append(self._audio_queue.get_nowait())
            except queue.Empty:
                break

        transcribed = False
        if audio_buffer:
            concat = np.concatenate(audio_buffer, axis=0).flatten()
            peak = float(np.max(np.abs(concat))) if len(concat) > 0 else 0.0
            if len(concat) >= int(self.SAMPLE_RATE * 0.12) and peak >= 0.0018:
                transcribed = bool(self._transcribe_buffer(audio_buffer))
            audio_buffer.clear()

        if not transcribed and self._empty_ptt_callback:
            cb, self._empty_ptt_callback = self._empty_ptt_callback, None
            try:
                cb()
            except Exception:
                pass

    def _open_input_stream(self, chunk_dur: float, audio_callback):
        """Open InputStream at 16kHz, falling back to device native rate + resampling if needed."""
        chunk_samples = int(self.SAMPLE_RATE * chunk_dur)
        try:
            stream = _sounddevice.InputStream(
                samplerate=self.SAMPLE_RATE,
                channels=1,
                dtype="float32",
                blocksize=chunk_samples,
                callback=audio_callback,
            )
            return stream, self.SAMPLE_RATE
        except Exception as primary_err:
            try:
                dev_info = _sounddevice.query_devices(kind="input") or {}
                native_sr = int(float(dev_info.get("default_samplerate") or 44100))
                if native_sr <= 0 or native_sr == self.SAMPLE_RATE:
                    raise primary_err
                native_block = max(256, int(native_sr * chunk_dur))
                stream = _sounddevice.InputStream(
                    samplerate=native_sr,
                    channels=1,
                    dtype="float32",
                    blocksize=native_block,
                    callback=audio_callback,
                )
                logger.info(f"[STT] Opened mic at native {native_sr}Hz (resampling to {self.SAMPLE_RATE}Hz).")
                return stream, native_sr
            except Exception:
                raise primary_err

    def _listen_loop(self):
        """Main loop: capture audio, detect speech (or record PTT), and transcribe."""
        ptt_mode = self._ptt_mode
        chunk_dur = self.PTT_CHUNK_DURATION if ptt_mode else self.CHUNK_DURATION
        max_silence = int(self.SILENCE_TIMEOUT / chunk_dur)
        audio_buffer, silence_chunks, is_speaking = [], 0, False
        pre_roll: deque = deque(maxlen=2)

        def audio_callback(indata, frames, time_info, status):
            if status:
                logger.debug(f"Audio status: {status}")
            self._audio_queue.put(indata.copy())

        try:
            stream, capture_sr = self._open_input_stream(chunk_dur, audio_callback)
            with stream:
                while self._running:
                    if self._flush_requested.is_set():
                        self._handle_flush(audio_buffer, ptt_mode)
                        is_speaking, silence_chunks = False, 0
                        pre_roll.clear()
                        if self._stop_after_flush.is_set():
                            self._running = False
                            break
                        continue
                    try:
                        chunk = self._audio_queue.get(timeout=0.1 if ptt_mode else 0.25)
                    except queue.Empty:
                        continue
                    if capture_sr != self.SAMPLE_RATE:
                        chunk = resample_audio(chunk, capture_sr, self.SAMPLE_RATE).reshape(-1, 1)
                    energy = float(np.sqrt(np.mean(chunk ** 2)))
                    self._set_audio_level(energy)
                    if ptt_mode:
                        audio_buffer.append(chunk)
                        continue
                    peak = float(np.max(np.abs(chunk)))
                    if self._calibrating:
                        # If user already speaks immediately on activation, capture it instead of dropping!
                        if energy > self.speech_threshold or peak > max(0.03, self.speech_threshold * 2.5):
                            if self._ambient_samples:
                                avg = float(np.mean(self._ambient_samples))
                                self.speech_threshold = max(0.005, min(0.025, avg * 2.0))
                            else:
                                self.speech_threshold = 0.010
                            self._calibrating = False
                        else:
                            self._ambient_samples.append(energy)
                            pre_roll.append(chunk)
                            if len(self._ambient_samples) >= 2:
                                avg = float(np.mean(self._ambient_samples))
                                self.speech_threshold = max(0.005, min(0.025, avg * 2.0))
                                self._calibrating = False
                                logger.info(
                                    f"[STT] Ambient noise calibrated: {avg:.4f}, dynamic speech threshold: {self.speech_threshold:.4f}"
                                )
                            continue
                    if energy > self.speech_threshold:
                        if not is_speaking and pre_roll:
                            audio_buffer.extend(pre_roll)
                            pre_roll.clear()
                        is_speaking, silence_chunks = True, 0
                        audio_buffer.append(chunk)
                    elif is_speaking:
                        silence_chunks += 1
                        audio_buffer.append(chunk)
                        if silence_chunks >= max_silence:
                            self._transcribe_buffer(audio_buffer)
                            audio_buffer.clear()
                            is_speaking, silence_chunks = False, 0
                    else:
                        pre_roll.append(chunk)
        except Exception as e:
            logger.error(f"[!] STT listen loop error: {e}")
            if self.on_error:
                try:
                    self.on_error(f"Microphone error: {e}")
                except Exception:
                    pass
        finally:
            self._running = False
            with self._audio_level_lock:
                self._audio_level = 0.0

    def _transcribe_groq(self, audio: np.ndarray, groq_key: str) -> Optional[str]:
        from groq import Groq
        wav_bytes = encode_wav_bytes(audio, sample_rate=self.SAMPLE_RATE)
        client = Groq(api_key=groq_key, timeout=15.0)
        resp = client.audio.transcriptions.create(
            file=("audio.wav", wav_bytes),
            model="whisper-large-v3-turbo",
            response_format="text",
            language="en",
        )
        raw_text = resp.text if hasattr(resp, "text") else str(resp)
        return _clean_transcript(raw_text)

    def transcribe_audio(self, audio: np.ndarray, vad_filter: bool = False) -> tuple[Optional[str], Optional[str]]:
        """Transcribe 16kHz mono float32 audio using Groq Whisper with automatic local Faster-Whisper fallback."""
        arr = normalize_speech_audio(audio)
        if arr.size == 0:
            return None, None

        groq_key = _resolve_groq_api_key()
        if groq_key:
            try:
                text = self._transcribe_groq(arr, groq_key)
                if text:
                    logger.info(f"[STT:Groq] Transcribed: {text}")
                    return text, "groq"
            except Exception as e:
                logger.warning(f"[STT] Groq Whisper failed, falling back to local model: {e}")

        model = self._ensure_local_model()
        if model:
            try:
                segments, _ = model.transcribe(arr, beam_size=3, language="en", vad_filter=vad_filter)
                full_text = _clean_transcript(" ".join(segment.text for segment in segments))
                if full_text:
                    logger.info(f"[STT:Local] Transcribed: {full_text}")
                    return full_text, "local"
            except Exception as e:
                logger.error(f"[!] Local transcription error: {e}")
        return None, None

    def transcribe_wav_bytes(self, wav_bytes: bytes) -> tuple[Optional[str], Optional[str]]:
        """Decode WAV bytes, resample to 16kHz, and transcribe spoken audio."""
        audio, src_sr = decode_wav_bytes(wav_bytes)
        if src_sr != self.SAMPLE_RATE:
            audio = resample_audio(audio, src_sr, self.SAMPLE_RATE)
        peak = float(np.max(np.abs(audio))) if audio.size > 0 else 0.0
        if audio.size < int(self.SAMPLE_RATE * 0.08) or peak < 0.0012:
            return None, None
        return self.transcribe_audio(audio, vad_filter=False)

    def _transcribe_buffer(self, audio_chunks: list) -> bool:
        """Concatenate audio chunks and run Groq Whisper (cloud) with Faster-Whisper fallback."""
        if not audio_chunks:
            return False
        audio = np.concatenate(audio_chunks, axis=0).flatten()
        text, _provider = self.transcribe_audio(audio, vad_filter=False)
        if text and self.on_transcript:
            self.on_transcript(text)
            return True
        return False


class LocalMicCaptureSession:
    """
    On-demand single-shot microphone capture for Web / PyWebView clients where browser
    SpeechRecognition or getUserMedia permissions are blocked or unavailable.
    """

    def __init__(self, stt_engine: Optional[STTEngine] = None):
        self._stt = stt_engine or STTEngine()
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._done_event = threading.Event()
        self._done_event.set()
        self._thread: Optional[threading.Thread] = None
        self._state: str = "idle"
        self._mode: str = "tap"
        self._transcript: str = ""
        self._provider: str = ""
        self._error: Optional[str] = None
        self._level: float = 0.0
        self._speech_detected: bool = False
        self._session_seq: int = 0

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "success": self._state != "error",
                "state": self._state,
                "mode": self._mode,
                "transcript": self._transcript,
                "provider": self._provider,
                "level": round(self._level, 4),
                "speech_detected": self._speech_detected,
                "error": self._error,
            }

    def start(self, mode: str = "tap") -> Dict[str, Any]:
        """Start recording from the default Windows input device in `tap` or `ptt` mode."""
        if not _ensure_imports():
            err = "Microphone dependencies (sounddevice) are not installed."
            with self._lock:
                self._state = "error"
                self._error = err
            return {"success": False, "state": "error", "error": err}

        # Stop any prior active capture cleanly before starting a new turn
        if self._thread and self._thread.is_alive():
            self._stop_event.set()
            self._thread.join(timeout=1.5)

        mode_clean = "ptt" if str(mode).lower() == "ptt" else "tap"
        with self._lock:
            self._session_seq += 1
            seq = self._session_seq
            self._mode = mode_clean
            self._state = "listening"
            self._transcript = ""
            self._provider = ""
            self._error = None
            self._level = 0.0
            self._speech_detected = False
            self._stop_event.clear()
            self._done_event.clear()

        ready_event = threading.Event()
        self._thread = threading.Thread(target=self._run_capture, args=(seq, mode_clean, ready_event), daemon=True)
        self._thread.start()
        ready_event.wait(timeout=1.5)
        return self.get_status()

    def stop(self, timeout: float = 12.0) -> Dict[str, Any]:
        """Finish capture immediately and return transcription result once ready."""
        self._stop_event.set()
        self._done_event.wait(timeout=timeout)
        return self.get_status()

    def _run_capture(self, seq: int, mode: str, ready_event: threading.Event):
        audio_q: queue.Queue = queue.Queue()
        chunk_dur = 0.1
        max_duration = 30.0 if mode == "ptt" else 14.0
        silence_limit_chunks = 11  # ~1.1s trailing silence after speech ends in tap mode
        min_active_chunks = 5      # Require brief onset before auto-stopping in tap mode
        pre_roll: deque = deque(maxlen=5)
        raw_history: list = []
        captured: list = []
        speech_started = False
        quiet_chunks = 0
        total_speech_chunks = 0
        capture_sr = self._stt.SAMPLE_RATE

        def _cb(indata, frames, time_info, status):
            audio_q.put(indata.copy())

        try:
            stream, capture_sr = self._stt._open_input_stream(chunk_dur, _cb)
        except Exception as e:
            err = f"Could not access microphone: {e}"
            logger.error(f"[LocalMic] {err}")
            with self._lock:
                if self._session_seq == seq:
                    self._state = "error"
                    self._error = err
            ready_event.set()
            self._done_event.set()
            return

        ready_event.set()
        started_at = time.monotonic()
        try:
            with stream:
                while not self._stop_event.is_set() and (time.monotonic() - started_at) < max_duration:
                    try:
                        chunk = audio_q.get(timeout=0.1)
                    except queue.Empty:
                        continue
                    if capture_sr != self._stt.SAMPLE_RATE:
                        chunk = resample_audio(chunk, capture_sr, self._stt.SAMPLE_RATE).reshape(-1, 1)

                    rms = float(np.sqrt(np.mean(chunk ** 2)))
                    peak = float(np.max(np.abs(chunk)))
                    level = min(1.0, rms * 10.0)
                    with self._lock:
                        if self._session_seq == seq:
                            self._level = level

                    if mode == "ptt":
                        captured.append(chunk)
                        if rms > 0.005 or peak > 0.015:
                            speech_started = True
                            with self._lock:
                                if self._session_seq == seq:
                                    self._speech_detected = True
                    else:
                        raw_history.append(chunk)
                        is_voice = rms > 0.006 or peak > 0.018
                        if is_voice:
                            if not speech_started:
                                speech_started = True
                                with self._lock:
                                    if self._session_seq == seq:
                                        self._speech_detected = True
                                if pre_roll:
                                    captured.extend(pre_roll)
                                    pre_roll.clear()
                            captured.append(chunk)
                            quiet_chunks = 0
                            total_speech_chunks += 1
                        elif speech_started:
                            captured.append(chunk)
                            quiet_chunks += 1
                            if total_speech_chunks >= 1 and quiet_chunks >= silence_limit_chunks and len(captured) >= min_active_chunks:
                                break
                        else:
                            pre_roll.append(chunk)

                # Drain any queued tail frames buffered before stop
                time.sleep(0.05)
                while not audio_q.empty():
                    try:
                        tail = audio_q.get_nowait()
                        if capture_sr != self._stt.SAMPLE_RATE:
                            tail = resample_audio(tail, capture_sr, self._stt.SAMPLE_RATE).reshape(-1, 1)
                        captured.append(tail) if (mode == "ptt" or speech_started) else raw_history.append(tail)
                    except queue.Empty:
                        break
        except Exception as e:
            err = f"Microphone stream failed: {e}"
            logger.error(f"[LocalMic] {err}")
            with self._lock:
                if self._session_seq == seq:
                    self._state = "error"
                    self._error = err
            self._done_event.set()
            return

        with self._lock:
            if self._session_seq != seq:
                self._done_event.set()
                return
            self._state = "processing"
            self._level = 0.0

        transcript = ""
        provider = ""
        audio_chunks = captured if captured else (raw_history if raw_history else list(pre_roll))
        if audio_chunks:
            concat = np.concatenate(audio_chunks, axis=0).flatten()
            peak = float(np.max(np.abs(concat))) if concat.size > 0 else 0.0
            if concat.size >= int(self._stt.SAMPLE_RATE * 0.12) and peak >= 0.0018:
                txt, prov = self._stt.transcribe_audio(concat, vad_filter=False)
                transcript = txt or ""
                provider = prov or ""

        with self._lock:
            if self._session_seq == seq:
                self._transcript = transcript
                self._provider = provider
                self._state = "done"
        self._done_event.set()
