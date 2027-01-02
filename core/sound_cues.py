"""Subtle sci-fi Arc-Reactor synthesized audio cues for JARVIS (zero external audio files).

Generates crisp, low-volume harmonic tones in pure NumPy and plays them non-blocking
via sounddevice when audio output is available. Gracefully no-ops in headless/CI environments.
"""
from __future__ import annotations

import threading
from typing import Optional

try:
    import numpy as np
except ImportError:
    np = None  # type: ignore

try:
    import sounddevice as sd
except (ImportError, OSError):
    sd = None  # type: ignore


_CUE_SPECS = {
    # (list of (freq_hz, duration_sec, gain))
    "wake": [(587.33, 0.065, 0.11), (880.0, 0.095, 0.13)],
    "ack": [(659.25, 0.06, 0.09), (987.77, 0.07, 0.10)],
    "done": [(523.25, 0.06, 0.09), (783.99, 0.07, 0.10), (1046.5, 0.11, 0.11)],
    "error": [(329.63, 0.09, 0.11), (261.63, 0.12, 0.11)],
}


def synthesize_cue(kind: str, sample_rate: int = 24000):
    """Synthesize a smooth enveloped harmonic chime array (float32)."""
    if np is None:
        return None
    spec = _CUE_SPECS.get((kind or "").strip().lower())
    if not spec:
        return None
    segments = []
    for freq, dur, gain in spec:
        n = max(1, int(sample_rate * dur))
        t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
        # Smooth attack/decay cosine envelope + subtle harmonic overtone for holographic warmth
        fade = max(1, int(n * 0.18))
        env = np.ones(n, dtype=np.float32)
        env[:fade] = np.linspace(0.0, 1.0, fade, dtype=np.float32)
        env[-fade:] = np.linspace(1.0, 0.0, fade, dtype=np.float32)
        wave = (
            np.sin(2.0 * np.pi * freq * t, dtype=np.float32)
            + 0.25 * np.sin(2.0 * np.pi * (freq * 2.0) * t, dtype=np.float32)
        ) * env * float(gain)
        segments.append(wave.astype(np.float32))
    return np.concatenate(segments) if segments else None


class SoundCuePlayer:
    """Thread-safe, opt-in sci-fi HUD chime player."""

    def __init__(self, enabled: bool = True, sample_rate: int = 24000):
        self.enabled = bool(enabled)
        self.sample_rate = int(sample_rate)
        self._cache: dict[str, object] = {}
        self._lock = threading.Lock()

    def _get_wave(self, kind: str):
        key = (kind or "").strip().lower()
        if key not in self._cache:
            self._cache[key] = synthesize_cue(key, sample_rate=self.sample_rate)
        return self._cache[key]

    def play(self, kind: str, *, blocking: bool = False) -> bool:
        """Play a short subtle HUD chime without interrupting voice or throwing errors."""
        if not self.enabled or sd is None or np is None:
            return False
        wave = self._get_wave(kind)
        if wave is None:
            return False

        def _worker() -> None:
            with self._lock:
                try:
                    sd.play(wave, samplerate=self.sample_rate, blocking=True)
                except Exception:
                    pass

        if blocking:
            _worker()
        else:
            threading.Thread(target=_worker, name=f"jarvis-chime-{kind}", daemon=True).start()
        return True
