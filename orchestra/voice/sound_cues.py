"""
OrchestraAI — Tactile Synth Sound Cues (STTEngine-Safe)
=========================================================
Synthesizes tiny crisp 22050Hz PCM WAV cues once via numpy and plays them through
`PyQt6.QtMultimedia.QSoundEffect` kept as strong references on the Qt main thread.

Why QSoundEffect:
  - Completely isolated from PortAudio / `sounddevice` used by STTEngine's mic capture,
    eliminating Windows WASAPI/MME device contention or stream dropouts.
  - Strictly per-cue cooldown-throttled (>= 80ms) and respects `ui_sound_effects_enabled`.
"""

from __future__ import annotations

import logging
import os
import tempfile
import time
import wave
from pathlib import Path
from typing import Dict, Optional

import numpy as np
from PyQt6.QtCore import QObject, QUrl
from PyQt6.QtGui import QGuiApplication

logger = logging.getLogger("orchestra.voice.sound_cues")

SAMPLE_RATE = 22050


def _write_wav(path: Path, samples: np.ndarray) -> None:
    pcm = np.clip(samples * 32767.0, -32768.0, 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(pcm.tobytes())


def _envelope_tone(freq_start: float, freq_end: float, dur_s: float, vol: float = 0.22) -> np.ndarray:
    n = max(1, int(SAMPLE_RATE * dur_s))
    t = np.linspace(0.0, dur_s, n, endpoint=False)
    freqs = np.linspace(freq_start, freq_end, n)
    phase = 2.0 * np.pi * np.cumsum(freqs) / SAMPLE_RATE
    # Smooth exponential attack/decay so zero click artifact occurs
    attack = np.minimum(1.0, t / 0.008)
    decay = np.exp(-t / max(0.015, dur_s * 0.42))
    return (np.sin(phase) * attack * decay * vol).astype(np.float32)


def generate_cue_buffers() -> Dict[str, np.ndarray]:
    """Generate all Cyber-HUD synth cues purely in numpy."""
    open_cue = np.concatenate([
        _envelope_tone(520.0, 780.0, 0.055, 0.16),
        _envelope_tone(880.0, 1040.0, 0.065, 0.18),
    ])
    close_cue = _envelope_tone(780.0, 340.0, 0.085, 0.16)
    click_cue = _envelope_tone(920.0, 620.0, 0.028, 0.14)
    listen_cue = np.concatenate([
        _envelope_tone(660.0, 880.0, 0.05, 0.18),
        _envelope_tone(880.0, 1180.0, 0.06, 0.16),
    ])
    snap_cue = np.concatenate([
        _envelope_tone(740.0, 1480.0, 0.045, 0.20),
        _envelope_tone(1480.0, 1760.0, 0.065, 0.15),
    ])
    step_cue = _envelope_tone(840.0, 1120.0, 0.055, 0.16)
    done_cue = np.concatenate([
        _envelope_tone(660.0, 660.0, 0.055, 0.16),
        _envelope_tone(880.0, 880.0, 0.055, 0.16),
        _envelope_tone(1320.0, 1320.0, 0.11, 0.19),
    ])
    error_cue = np.concatenate([
        _envelope_tone(320.0, 240.0, 0.075, 0.20),
        _envelope_tone(240.0, 180.0, 0.10, 0.18),
    ])
    return {
        "open": open_cue,
        "close": close_cue,
        "click": click_cue,
        "listen_start": listen_cue,
        "snap": snap_cue,
        "step": step_cue,
        "done": done_cue,
        "error": error_cue,
    }


class SoundCuePlayer(QObject):
    """Main-thread QSoundEffect pool with strong references & cooldown throttling."""

    COOLDOWN_SEC = 0.085

    def __init__(self, cache_dir: Optional[Path] = None, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._cache_dir = Path(cache_dir or (Path(tempfile.gettempdir()) / "orchestra_ai_sfx"))
        self._effects: Dict[str, object] = {}
        self._wav_paths: Dict[str, Path] = {}
        self._last_played: Dict[str, float] = {}
        self._initialized = False

    @staticmethod
    def _is_enabled() -> bool:
        try:
            from ..config import settings
            return bool(getattr(settings, "ui_sound_effects_enabled", True))
        except Exception:
            return True

    @staticmethod
    def _is_headless() -> bool:
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen" or os.environ.get("PYTEST_CURRENT_TEST"):
            return True
        try:
            return QGuiApplication.platformName() == "offscreen"
        except Exception:
            return False

    def ensure_ready(self) -> None:
        if self._initialized:
            return
        self._initialized = True
        try:
            self._cache_dir.mkdir(parents=True, exist_ok=True)
            cues = generate_cue_buffers()
            for name, samples in cues.items():
                wav_path = self._cache_dir / f"cue_{name}.wav"
                if not wav_path.is_file():
                    _write_wav(wav_path, samples)
                self._wav_paths[name] = wav_path

            if self._is_headless():
                return

            from PyQt6.QtMultimedia import QSoundEffect
            for name, wav_path in self._wav_paths.items():
                eff = QSoundEffect(self)  # parented & stored strongly in self._effects
                eff.setSource(QUrl.fromLocalFile(str(wav_path)))
                eff.setLoopCount(1)
                eff.setVolume(0.45)
                self._effects[name] = eff
        except Exception as e:
            logger.debug(f"SoundCuePlayer initialization skipped: {e}")

    def should_play(self, cue_name: str, now: Optional[float] = None) -> bool:
        if not self._is_enabled():
            return False
        ts = time.monotonic() if now is None else float(now)
        last = self._last_played.get(cue_name, -1e9)
        if (ts - last) < self.COOLDOWN_SEC:
            return False
        self._last_played[cue_name] = ts
        return True

    def play(self, cue_name: str) -> bool:
        if not self.should_play(cue_name):
            return False
        self.ensure_ready()
        if self._is_headless():
            return True
        eff = self._effects.get(cue_name)
        if eff is None:
            return False
        try:
            eff.play()
            return True
        except Exception as e:
            logger.debug(f"SoundCuePlayer.play({cue_name}) skipped: {e}")
            return False


_cue_player: Optional[SoundCuePlayer] = None


def get_sound_player(parent: Optional[QObject] = None) -> SoundCuePlayer:
    global _cue_player
    if _cue_player is None:
        _cue_player = SoundCuePlayer(parent=parent)
    return _cue_player


def play_ui_cue(cue_name: str) -> bool:
    return get_sound_player().play(cue_name)

