"""Opt-in real-time multilingual microphone controller for JARVIS.

The existing VoiceEngine remains the single TTS implementation. This module only
captures speech and forwards recognized text to the existing JarvisApp handler.
"""
from __future__ import annotations

import collections
import json
import logging
import queue
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

log = logging.getLogger("jarvis.realtime_voice")

try:
    import numpy as np
except ImportError:
    np = None
try:
    import sounddevice as sd
except ImportError:
    sd = None
try:
    from faster_whisper import WhisperModel
except ImportError:
    WhisperModel = None
try:
    from vosk import KaldiRecognizer, Model as VoskModel
except ImportError:
    KaldiRecognizer = VoskModel = None
try:
    import warnings as _warnings
    _root_logger = logging.getLogger()
    _prev_root_level = _root_logger.level
    _root_logger.setLevel(logging.ERROR)
    try:
        with _warnings.catch_warnings():
            _warnings.simplefilter("ignore")
            from openwakeword.model import Model as OpenWakeWordModel
    finally:
        _root_logger.setLevel(_prev_root_level)
except ImportError:
    OpenWakeWordModel = None
try:
    import speech_recognition as sr
except ImportError:
    sr = None


@dataclass
class VoiceConfig:
    enabled: bool = False
    sample_rate: int = 16000
    frame_ms: int = 80
    wake_word: str = "hey jarvis"
    language_mode: str = "hinglish"
    stt_provider: str = "auto"
    allow_online_stt: bool = False
    online_locale: str = "en-IN"
    whisper_model: str = "small"
    vosk_hi_path: str = "models/vosk-model-small-hi-0.22"
    vosk_en_path: str = "models/vosk-model-small-en-in-0.4"
    barge_in_enabled: bool = True
    dedup_window_sec: float = 4.0
    energy_threshold: float = 0.012
    silence_frames: int = 16
    max_utterance_sec: float = 12.0
    wake_threshold: float = 0.55
    follow_up_window_sec: float = 10.0


class RealtimeVoiceController:
    """Bounded, opt-in audio capture; no second command router or TTS engine."""

    def __init__(
        self,
        command_handler: Callable[[str], str],
        tts_speak: Optional[Callable[[str], None]] = None,
        tts_stop: Optional[Callable[[], None]] = None,
        tts_is_speaking: Optional[Callable[[], bool]] = None,
        status_callback: Optional[Callable[[str, str], None]] = None,
        config: Optional[VoiceConfig] = None,
        cue_fn: Optional[Callable[[str], str]] = None,
    ) -> None:
        self.cfg = config or VoiceConfig()
        self.command_handler = command_handler
        self.tts_speak = tts_speak
        self.tts_stop = tts_stop
        self.tts_is_speaking = tts_is_speaking or (lambda: False)
        self.status_callback = status_callback
        self.cue_fn = cue_fn
        self._follow_up_until: float = 0.0
        self._cue_thread: Optional[threading.Thread] = None
        self._enabled = threading.Event()
        self._stop = threading.Event()
        self._frames: queue.Queue[bytes] = queue.Queue(maxsize=80)
        self._commands: queue.Queue[str] = queue.Queue(maxsize=8)
        self._stream = None
        self._audio_thread = None
        self._command_thread = None
        self._lock = threading.RLock()
        self._state = "disabled"
        self._detail = "Microphone is off."
        self._last_heard = ""
        self._last_reply = ""
        self._last_commands = collections.deque(maxlen=20)
        self._whisper = None
        self._vosk = None
        self._wake = None
        self._backend = "none"
        self._models_loaded = False
        self._initialization_errors: list[str] = []
        self._online_recognizer = sr.Recognizer() if sr is not None else None
        if self.cfg.enabled:
            self.enable_listening()

    def _status(self, state: str, detail: str = "") -> None:
        with self._lock:
            self._state, self._detail = state, detail
        if self.status_callback:
            try:
                self.status_callback(state, detail)
            except Exception:
                log.exception("Voice status callback failed")

    def get_status(self) -> dict:
        return {"enabled": self._enabled.is_set(), "state": self._state,
                "detail": self._detail, "stt_backend": self._backend,
                "online_stt_allowed": self.cfg.allow_online_stt,
                "last_heard": self._last_heard, "last_reply": self._last_reply}

    def get_diagnostics(self) -> dict:
        """Report voice prerequisites without opening the microphone or downloading models."""
        model_paths = {
            "vosk_hindi": str(Path(self.cfg.vosk_hi_path)),
            "vosk_english": str(Path(self.cfg.vosk_en_path)),
        }
        return {
            **self.get_status(),
            "dependencies": {
                "numpy": np is not None,
                "sounddevice": sd is not None,
                "faster_whisper": WhisperModel is not None,
                "vosk": VoskModel is not None,
                "openwakeword": OpenWakeWordModel is not None,
                "speech_recognition": sr is not None,
            },
            "model_directories": {
                name: {"path": path, "exists": Path(path).is_dir()}
                for name, path in model_paths.items()
            },
            "whisper_model": self.cfg.whisper_model,
            "models_loaded": self._models_loaded,
            "wake_word_engine_loaded": self._wake is not None,
            "microphone_open": self._stream is not None,
            "initialization_errors": list(self._initialization_errors),
            "note": "Diagnostics do not request microphone access or download model files.",
        }

    def _load_models(self) -> None:
        if self._models_loaded:
            return
        self._initialization_errors.clear()
        pref = self.cfg.stt_provider.lower()
        if pref in {"auto", "faster_whisper"} and WhisperModel is not None:
            try:
                self._whisper = WhisperModel(
                    self.cfg.whisper_model,
                    device="cpu",
                    compute_type="int8",
                    local_files_only=True,
                )
                self._backend = "faster_whisper"
            except Exception as exc:
                self._initialization_errors.append(f"Whisper: {exc}")
                log.warning("Whisper model unavailable: %s", exc)
        if self._whisper is None and pref in {"auto", "vosk"} and VoskModel is not None:
            for path in (self.cfg.vosk_hi_path, self.cfg.vosk_en_path):
                if Path(path).is_dir():
                    try:
                        self._vosk = VoskModel(path)
                        self._backend = "vosk"
                        break
                    except Exception as exc:
                        self._initialization_errors.append(f"Vosk ({path}): {exc}")
                        log.warning("Vosk model unavailable at %s: %s", path, exc)
        if (
            self._backend == "none"
            and self.cfg.allow_online_stt
            and pref in {"auto", "online", "google"}
            and self._online_recognizer is not None
        ):
            self._backend = "online-google"
        if self.cfg.wake_word.lower().strip() in {"hey jarvis", "jarvis"} and OpenWakeWordModel is not None:
            try:
                _rl = logging.getLogger()
                _pl = _rl.level
                _rl.setLevel(logging.ERROR)
                try:
                    with _warnings.catch_warnings():
                        _warnings.simplefilter("ignore")
                        self._wake = OpenWakeWordModel(wakeword_models=["hey_jarvis"], download_models=False)
                finally:
                    _rl.setLevel(_pl)
            except Exception as exc:
                self._initialization_errors.append(f"Wake-word model: {exc}")
                log.info("openWakeWord unavailable; transcript wake-word fallback active: %s", exc)
        # Retry model discovery on a later explicit voice-on if no STT backend loaded.
        self._models_loaded = self._backend != "none"

    def _in_follow_up_window(self) -> bool:
        return self.cfg.follow_up_window_sec > 0 and time.monotonic() < self._follow_up_until

    def _speak_cue_async(self, kind: str) -> None:
        if not self.tts_speak or not self._enabled.is_set() or self._stop.is_set():
            return
        phrase = ""
        if self.cue_fn:
            try:
                phrase = str(self.cue_fn(kind) or "").strip()
            except Exception:
                phrase = ""
        if not phrase:
            phrase = "Sun raha hoon Boss." if kind == "listening" else "Ek second, check karta hoon."

        def _worker() -> None:
            if not self._enabled.is_set() or self._stop.is_set():
                return
            try:
                self.tts_speak(phrase)
            except Exception:
                log.exception("Spoken cue failed (%s)", kind)

        t = threading.Thread(target=_worker, name=f"jarvis-cue-{kind}", daemon=True)
        self._cue_thread = t
        t.start()

    def enable_listening(self) -> bool:
        if sd is None or np is None:
            self._status("unavailable", "Install sounddevice and numpy to enable microphone input.")
            return False
        if self._enabled.is_set():
            return True
        for old_thread in (self._audio_thread, self._command_thread):
            if old_thread and old_thread.is_alive():
                self._status("unavailable", "Previous voice worker is still shutting down; try voice on again shortly.")
                return False
        self._status("initializing", "Checking offline speech and wake-word models. Missing models will download automatically after microphone opt-in.")
        try:
            self._load_models()
        except Exception as exc:
            self._status("unavailable", f"Speech model initialization failed: {exc}")
            return False
        if self._backend == "none":
            detail = "No permitted STT backend is available. Install an offline model or enable online STT in Dashboard."
            if self._initialization_errors:
                detail += " " + "; ".join(self._initialization_errors)
            log.warning(detail)
            self._status("unavailable", detail)
            if self.tts_speak:
                threading.Thread(
                    target=lambda: self.tts_speak("Mic backend ready nahi hai Boss, Dashboard check kar lein."),
                    daemon=True,
                ).start()
            return False
        with self._lock:
            if self._enabled.is_set():
                return True
            self._stop.clear()
            self._enabled.set()
            self._audio_thread = threading.Thread(target=self._audio_loop, name="jarvis-mic", daemon=True)
            self._command_thread = threading.Thread(target=self._command_loop, name="jarvis-voice-commands", daemon=True)
            self._audio_thread.start()
            self._command_thread.start()
        self._follow_up_until = time.monotonic() + max(0.0, float(self.cfg.follow_up_window_sec))
        self._status("listening_command", "Listening — boliye.")
        self._speak_cue_async("listening")
        return True

    def disable_listening(self) -> None:
        self._enabled.clear()
        self._stop.set()
        self._follow_up_until = 0.0
        if self.tts_stop:
            try:
                self.tts_stop()
            except Exception:
                pass
        self._close_stream()
        old_audio, old_command = self._audio_thread, self._command_thread
        for thread in (old_audio, old_command):
            if thread and thread.is_alive() and thread is not threading.current_thread():
                thread.join(timeout=2.0)
        self._audio_thread = old_audio if old_audio and old_audio.is_alive() else None
        self._command_thread = old_command if old_command and old_command.is_alive() else None
        self._drain(self._frames)
        self._drain(self._commands)
        self._status("disabled", "Microphone released. Keyboard input remains active.")

    def toggle_listening(self) -> bool:
        if self._enabled.is_set():
            self.disable_listening()
            return False
        return self.enable_listening()

    @staticmethod
    def _drain(q: queue.Queue) -> None:
        while True:
            try:
                q.get_nowait()
            except queue.Empty:
                return

    def _open_stream(self) -> None:
        def callback(indata, frames, time_info, status):
            if status:
                log.debug("Audio input status: %s", status)
            if self._enabled.is_set():
                try:
                    self._frames.put_nowait(bytes(indata))
                except queue.Full:
                    try:
                        self._frames.get_nowait()
                        self._frames.put_nowait(bytes(indata))
                    except queue.Empty:
                        pass
        self._stream = sd.RawInputStream(samplerate=self.cfg.sample_rate,
            blocksize=int(self.cfg.sample_rate * self.cfg.frame_ms / 1000),
            channels=1, dtype="int16", callback=callback)
        self._stream.start()

    def _close_stream(self) -> None:
        stream, self._stream = self._stream, None
        if stream:
            try:
                stream.stop()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass

    def _transcribe(self, pcm):
        if self._whisper is not None:
            lang = {"hi": "hi", "en": "en", "hinglish": "hi"}.get(self.cfg.language_mode)
            segments, _ = self._whisper.transcribe(pcm.astype(np.float32) / 32768.0,
                language=lang, beam_size=1, vad_filter=True)
            return " ".join(s.text.strip() for s in segments).strip()
        if self._vosk is not None and KaldiRecognizer is not None:
            rec = KaldiRecognizer(self._vosk, self.cfg.sample_rate)
            rec.AcceptWaveform(pcm.tobytes())
            return str(json.loads(rec.FinalResult()).get("text", "")).strip()
        if self.cfg.allow_online_stt and self._online_recognizer is not None and sr is not None:
            audio = sr.AudioData(pcm.tobytes(), self.cfg.sample_rate, 2)
            locale = "hi-IN" if self.cfg.language_mode == "hi" else self.cfg.online_locale
            try:
                return str(self._online_recognizer.recognize_google(audio, language=locale)).strip()
            except sr.UnknownValueError:
                return ""
        return ""

    def _wake_detected(self, pcm) -> bool:
        if self._wake is None:
            return False
        try:
            return any(float(v) >= self.cfg.wake_threshold for v in self._wake.predict(pcm).values())
        except Exception:
            return False

    def _audio_loop(self) -> None:
        frames, silence, active = [], 0, False
        pre_roll = collections.deque(maxlen=6)  # ~480ms pre-roll so first words are never clipped
        last_wake = 0.0
        frame_limit = max(1, int(self.cfg.max_utterance_sec * 1000 / self.cfg.frame_ms))
        while self._enabled.is_set() and not self._stop.is_set():
            if self._stream is None:
                try:
                    self._open_stream()
                    if self._in_follow_up_window():
                        self._status("listening_command", "Listening — boliye.")
                    else:
                        self._status("idle_wake_wait", "Waiting for wake word.")
                except Exception as exc:
                    self._status("unavailable", f"Microphone unavailable: {exc}")
                    self._enabled.clear()
                    return
            try:
                raw = self._frames.get(timeout=0.25)
            except queue.Empty:
                continue
            pcm = np.frombuffer(raw, dtype=np.int16)
            if pcm.size == 0:
                continue
            if self.tts_is_speaking():
                if self.cfg.barge_in_enabled and float(np.sqrt(np.mean(pcm.astype(np.float32) ** 2))) > 1800:
                    if self.tts_stop:
                        self.tts_stop()
                    # Immediately keep the triggering audio frame + pre-roll so user's opening words aren't clipped
                    frames = list(pre_roll) + [pcm]
                    silence = 0
                    active = True
                    self._follow_up_until = time.monotonic() + max(0.0, float(self.cfg.follow_up_window_sec))
                    self._status("listening_command", "Listening — boliye.")
                else:
                    pre_roll.append(pcm)
                continue
            if not active:
                if self._wake_detected(pcm):
                    last_wake = time.monotonic()
                    self._follow_up_until = time.monotonic() + max(0.0, float(self.cfg.follow_up_window_sec))
                    self._status("listening_command", "Wake word detected.")
                # Without the wake engine, transcript fallback still requires the wake word (unless in follow-up window).
                if self._wake is not None and not self._in_follow_up_window() and time.monotonic() - last_wake > 15:
                    continue
            rms = float(np.sqrt(np.mean((pcm.astype(np.float32) / 32768.0) ** 2)))
            if rms >= self.cfg.energy_threshold:
                if not active and pre_roll:
                    frames.extend(pre_roll)
                    pre_roll.clear()
                frames.append(pcm)
                silence = 0
                active = True
                self._status("listening_command", "Capturing speech.")
            elif not active:
                pre_roll.append(pcm)
            elif active:
                frames.append(pcm)
                silence += 1
            if active and (silence >= self.cfg.silence_frames or len(frames) >= frame_limit):
                captured = np.concatenate(frames)
                frames, silence, active = [], 0, False
                if len(captured) >= int(self.cfg.sample_rate * 0.35):
                    self._status("transcribing", "Recognizing speech.")
                    try:
                        transcript = self._transcribe(captured)
                    except Exception as exc:
                        log.warning("Transcription failed: %s", exc)
                        transcript = ""
                    if not self._enabled.is_set() or self._stop.is_set():
                        break
                    self._accept_transcript(transcript, last_wake)

        self._close_stream()

    def _accept_transcript(self, transcript: str, last_wake: float) -> None:
        text = " ".join((transcript or "").lower().split())
        if not text:
            if self._in_follow_up_window():
                self._status("listening_command", "Still listening…")
            else:
                self._status("idle_wake_wait", "No clear speech recognized.")
            return
        in_follow_up = self._in_follow_up_window()
        wake = self.cfg.wake_word.lower().strip()
        if self._wake is None:
            if not in_follow_up and not text.startswith(wake) and not text.startswith("jarvis"):
                self._status("idle_wake_wait", "Waiting for wake word.")
                return
            for prefix in (wake, "hey jarvis", "ok jarvis", "jarvis"):
                if text.startswith(prefix):
                    text = text[len(prefix):].strip(" ,.:")
                    break
        elif not in_follow_up and time.monotonic() - last_wake > 15:
            return
        if not text:
            self._status("listening_command", "Wake word accepted; waiting for command.")
            return
        now = time.monotonic()
        if any(old == text and now - ts < self.cfg.dedup_window_sec for old, ts in self._last_commands):
            return
        self._last_commands.append((text, now))
        try:
            self._commands.put_nowait(text)
        except queue.Full:
            log.warning("Voice command queue full; dropping recognized command.")

    def _command_loop(self) -> None:
        while self._enabled.is_set() and not self._stop.is_set():
            try:
                command = self._commands.get(timeout=0.25)
            except queue.Empty:
                continue
            # Discard queued work if listening was disabled after dequeue.
            if not self._enabled.is_set() or self._stop.is_set():
                continue
            self._last_heard = command
            self._status("processing", "Executing recognized command.")
            cue_timer: Optional[threading.Timer] = None
            if self.tts_speak and self._enabled.is_set():
                cue_timer = threading.Timer(0.75, lambda: self._speak_cue_async("thinking"))
                cue_timer.daemon = True
                cue_timer.start()
            try:
                reply = self.command_handler(command)
            except Exception:
                log.exception("Voice command handler failed")
                reply = "Command execute karte waqt error aaya."
            finally:
                if cue_timer is not None:
                    cue_timer.cancel()
            cue_t = self._cue_thread
            if cue_t and cue_t.is_alive() and cue_t is not threading.current_thread():
                cue_t.join(timeout=4.0)
            self._last_reply = str(reply or "")[:400]
            if reply and self.tts_speak and self._enabled.is_set():
                self._status("speaking", "JARVIS is speaking.")
                try:
                    self.tts_speak(str(reply))
                except Exception:
                    log.exception("Voice TTS callback failed")
            if self._enabled.is_set():
                if self.cfg.follow_up_window_sec > 0:
                    self._follow_up_until = time.monotonic() + float(self.cfg.follow_up_window_sec)
                    self._status("listening_command", f"Follow-up listening ({int(self.cfg.follow_up_window_sec)}s).")
                else:
                    self._status("idle_wake_wait", "Waiting for wake word.")

    def shutdown(self) -> None:
        self.disable_listening()
