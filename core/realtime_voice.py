"""Opt-in real-time multilingual microphone controller for JARVIS powered by TinyASR.

The existing VoiceEngine remains the single TTS implementation. This module only
captures speech locally and transcribes it offline with TinyASR (pytinyasr) before
forwarding recognized text to the existing JarvisApp handler.
"""
from __future__ import annotations

import collections
import json
import logging
import os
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
except (ImportError, OSError):
    sd = None
try:
    import pytinyasr
except (ImportError, OSError):
    pytinyasr = None


@dataclass
class VoiceConfig:
    enabled: bool = False
    sample_rate: int = 16000
    frame_ms: int = 80
    wake_word: str = "hey jarvis"
    language_mode: str = "hinglish"
    stt_provider: str = "tinyasr"
    allow_online_stt: bool = False
    online_locale: str = "en-IN"
    groq_api_key: str = ""
    barge_in_enabled: bool = True
    dedup_window_sec: float = 4.0
    energy_threshold: float = 0.012
    silence_frames: int = 11
    max_utterance_sec: float = 12.0
    wake_threshold: float = 0.55
    follow_up_window_sec: float = 10.0
    input_device: str = ""
    tinyasr_threads: int = 4
    tinyasr_cache_dir: str = ""
    tinyasr_context: str = (
        "JARVIS, Hey JARVIS, Boss, YouTube, Chrome, WhatsApp, Notepad, "
        "Dashboard, screenshot, volume, battery, weather, time"
    )


class RealtimeVoiceController:
    """Bounded, opt-in offline TinyASR audio capture; no second command router or TTS engine."""

    def __init__(
        self,
        command_handler: Callable[[str], str],
        tts_speak: Optional[Callable[[str], None]] = None,
        tts_stop: Optional[Callable[[], None]] = None,
        tts_is_speaking: Optional[Callable[[], bool]] = None,
        status_callback: Optional[Callable[[str, str], None]] = None,
        config: Optional[VoiceConfig] = None,
        cue_fn: Optional[Callable[[str], str]] = None,
        sound_cue_fn: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.cfg = config or VoiceConfig()
        self.command_handler = command_handler
        self.tts_speak = tts_speak
        self.tts_stop = tts_stop
        self.tts_is_speaking = tts_is_speaking or (lambda: False)
        self.status_callback = status_callback
        self.cue_fn = cue_fn
        self.sound_cue_fn = sound_cue_fn
        self._follow_up_until: float = 0.0
        self._cue_thread: Optional[threading.Thread] = None
        self._enabled = threading.Event()
        self._stop = threading.Event()
        self._barge_in_event = threading.Event()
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
        self._wake = None
        self._backend = "none"
        self._models_loaded = False
        self._initialization_errors: list[str] = []
        self._tinyasr_models: dict[str, object] = {}
        self._tinyasr_lid = None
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
        """Report offline TinyASR voice prerequisites without opening the microphone."""
        return {
            **self.get_status(),
            "dependencies": {
                "numpy": np is not None,
                "sounddevice": sd is not None,
                "tinyasr": pytinyasr is not None,
            },
            "models_loaded": self._models_loaded,
            "loaded_languages": sorted(self._tinyasr_models.keys()),
            "microphone_open": self._stream is not None,
            "initialization_errors": list(self._initialization_errors),
            "note": "Offline TinyASR voice engine (local INT4 CPU speech recognition; zero API key required).",
        }

    def _required_tinyasr_languages(self) -> tuple[str, ...]:
        mode = (self.cfg.language_mode or "hinglish").strip().lower()
        if mode in {"en", "english"}:
            return ("en",)
        if mode in {"hi", "hindi"}:
            return ("hi",)
        return ("en", "hi")

    def _tinyasr_cache_path(self) -> Optional[Path]:
        raw = (self.cfg.tinyasr_cache_dir or "").strip()
        return Path(raw) if raw else None

    def _load_models(self) -> None:
        needed = self._required_tinyasr_languages()
        if self._models_loaded and all(lang in self._tinyasr_models for lang in needed):
            return
        self._initialization_errors.clear()
        if pytinyasr is None:
            self._backend = "none"
            self._models_loaded = False
            self._initialization_errors.append("pytinyasr package is not installed.")
            return

        threads = max(1, min(int(self.cfg.tinyasr_threads or 4), os.cpu_count() or 4))
        cache_dir = self._tinyasr_cache_path()
        for lang in needed:
            if lang in self._tinyasr_models:
                continue
            try:
                self._tinyasr_models[lang] = pytinyasr.Model.from_pretrained(
                    lang,
                    threads=threads,
                    cache_dir=cache_dir,
                )
            except Exception as exc:
                msg = f"TinyASR model '{lang}' failed to load: {exc}"
                log.warning(msg)
                self._initialization_errors.append(msg)

        if len(self._tinyasr_models) > 1 and self._tinyasr_lid is None:
            try:
                self._tinyasr_lid = pytinyasr.LanguageDetector.from_pretrained(
                    threads=max(1, min(2, threads)),
                    cache_dir=cache_dir,
                )
            except Exception as exc:
                log.debug("TinyASR LanguageDetector unavailable (defaulting to en/hi fallback): %s", exc)

        if self._tinyasr_models:
            self._backend = "tinyasr"
            self._models_loaded = True
        else:
            self._backend = "none"
            self._models_loaded = False

    def _close_tinyasr(self) -> None:
        with self._lock:
            models = list(self._tinyasr_models.values())
            self._tinyasr_models.clear()
            lid, self._tinyasr_lid = self._tinyasr_lid, None
            self._models_loaded = False
        for obj in (*models, lid):
            if obj is not None:
                try:
                    obj.close()
                except Exception:
                    pass

    def _in_follow_up_window(self) -> bool:
        return self.cfg.follow_up_window_sec > 0 and time.monotonic() < self._follow_up_until

    def _speak_cue_async(self, kind: str, command: str = "") -> None:
        if not self.tts_speak or not self._enabled.is_set() or self._stop.is_set():
            return
        phrase = ""
        if self.cue_fn:
            try:
                try:
                    phrase = str(self.cue_fn(kind, command) or "").strip()  # type: ignore[call-arg]
                except TypeError:
                    phrase = str(self.cue_fn(kind) or "").strip()
            except Exception as exc:
                log.warning("Voice cue callback failed (%s): %s", kind, exc)
                phrase = ""
        if not phrase:
            phrase = "Sun raha hoon Boss." if kind == "listening" else "Ek second Boss, check karke batata hoon."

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

    def _speak_alert_async(self, phrase: str) -> None:
        text = (phrase or "").strip()
        if not text or not self.tts_speak:
            return

        def _worker() -> None:
            try:
                self.tts_speak(text)
            except Exception:
                log.exception("Spoken alert failed")

        threading.Thread(target=_worker, name="jarvis-voice-alert", daemon=True).start()

    def enable_listening(self) -> bool:
        if sd is None or np is None:
            self._status("unavailable", "Install sounddevice and numpy to enable microphone input.")
            self._speak_alert_async("Microphone driver ready nahi hai Boss.")
            return False
        if self._enabled.is_set():
            return True
        self._stop.set()
        for old_thread in (self._audio_thread, self._command_thread):
            if old_thread and old_thread.is_alive() and old_thread is not threading.current_thread():
                old_thread.join(timeout=1.2)
            if old_thread and old_thread.is_alive():
                self._status("unavailable", "Previous voice worker is still shutting down; try voice on again shortly.")
                return False
        self._audio_thread = None
        self._command_thread = None
        self._status("initializing", "Checking offline speech and wake-word models. Missing models will download automatically after microphone opt-in.")
        try:
            self._load_models()
        except Exception as exc:
            self._status("unavailable", f"Speech model initialization failed: {exc}")
            self._speak_alert_async("Speech engine start nahi ho paaya Boss.")
            return False
        if self._backend == "none":
            detail = "No permitted STT backend is available. Install an offline model or enable online STT in Dashboard."
            if self._initialization_errors:
                detail += " " + "; ".join(self._initialization_errors)
            log.warning(detail)
            self._status("unavailable", detail)
            self._speak_alert_async("Mic backend ready nahi hai Boss, Dashboard check kar lein.")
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
            except Exception as exc:
                log.debug("tts_stop failed: %s", exc)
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

    @staticmethod
    def list_input_devices() -> list[dict]:
        """List available system microphone input devices for the Dashboard picker."""
        if sd is None:
            return []
        try:
            devices = sd.query_devices()
            default_in = None
            try:
                def_dev = getattr(sd.default, "device", None)
                if isinstance(def_dev, (list, tuple)) and len(def_dev) >= 1:
                    default_in = def_dev[0]
            except Exception:
                default_in = None
            out: list[dict] = []
            for idx, d in enumerate(devices):
                if int(d.get("max_input_channels", 0) or 0) > 0:
                    out.append({
                        "index": idx,
                        "name": str(d.get("name") or f"Mic {idx}").strip(),
                        "is_default": (idx == default_in),
                    })
            return out
        except Exception as exc:
            log.debug("Could not enumerate input devices: %s", exc)
            return []

    def _resolve_input_device(self):
        raw = (self.cfg.input_device or "").strip()
        if not raw or raw.lower() in {"default", "auto", "system"}:
            return None
        if raw.isdigit():
            return int(raw)
        low = raw.lower()
        for dev in self.list_input_devices():
            if low in str(dev.get("name", "")).lower():
                return int(dev["index"])
        return None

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
        stream_kwargs = {
            "samplerate": self.cfg.sample_rate,
            "blocksize": int(self.cfg.sample_rate * self.cfg.frame_ms / 1000),
            "channels": 1,
            "dtype": "int16",
            "callback": callback,
        }
        chosen_dev = self._resolve_input_device()
        if chosen_dev is not None:
            stream_kwargs["device"] = chosen_dev
        self._stream = sd.RawInputStream(**stream_kwargs)
        self._stream.start()

    def _close_stream(self) -> None:
        stream, self._stream = self._stream, None
        if stream:
            try:
                stream.stop()
            except Exception as exc:
                log.debug("Audio stream stop failed: %s", exc)
            try:
                stream.close()
            except Exception as exc:
                log.debug("Audio stream close failed: %s", exc)

    def _transcribe_groq_whisper(self, pcm) -> str:
        """Delegate opt-in online hybrid STT to core.cloud_stt with automatic TinyASR fallback."""
        api_key = (self.cfg.groq_api_key or "").strip()
        if not api_key or not self.cfg.allow_online_stt:
            return ""
        from core.cloud_stt import transcribe_pcm_groq
        text = transcribe_pcm_groq(
            pcm.tobytes(),
            api_key=api_key,
            sample_rate=int(self.cfg.sample_rate or 16000),
            language_mode=str(self.cfg.language_mode or "hinglish"),
            prompt=str(self.cfg.tinyasr_context or "JARVIS, Hey JARVIS, Boss"),
        )
        if text:
            self._backend = "hybrid-cloud+tinyasr"
        return text

    def _transcribe(self, pcm):
        # Hybrid mode: sub-300ms Groq Whisper turbo when online key + opt-in enabled, else offline TinyASR
        if self.cfg.allow_online_stt and (self.cfg.groq_api_key or "").strip():
            cloud_text = self._transcribe_groq_whisper(pcm)
            if cloud_text:
                return cloud_text
        if not self._tinyasr_models:
            return ""
        mode = (self.cfg.language_mode or "hinglish").strip().lower()
        context = (self.cfg.tinyasr_context or "").strip() or None

        if mode in {"hi", "hindi"} and "hi" in self._tinyasr_models:
            order = ["hi"]
        elif mode in {"en", "english"} and "en" in self._tinyasr_models:
            order = ["en"]
        else:
            primary = "en" if "en" in self._tinyasr_models else next(iter(self._tinyasr_models))
            if self._tinyasr_lid is not None and "en" in self._tinyasr_models and "hi" in self._tinyasr_models:
                try:
                    det = self._tinyasr_lid.detect(pcm, ["en", "hi"])
                    if det and getattr(det, "language", "") == "hi" and float(getattr(det, "probability", 0.0)) >= 0.55:
                        primary = "hi"
                    elif det and getattr(det, "language", "") == "en":
                        primary = "en"
                except Exception as exc:
                    log.debug("TinyASR language detection failed: %s", exc)
            order = [primary] + [lang for lang in self._tinyasr_models if lang != primary]

        for lang in order:
            model = self._tinyasr_models.get(lang)
            if model is None:
                continue
            try:
                res = model.transcribe(pcm, lang, context=context)
                text = str(getattr(res, "text", "") or "").strip()
                if text:
                    return text
            except Exception as exc:
                log.warning("TinyASR transcription failed (%s): %s", lang, exc)
        return ""

    def _wake_detected(self, pcm) -> bool:
        if self._wake is None:
            return False
        try:
            return any(float(v) >= self.cfg.wake_threshold for v in self._wake.predict(pcm).values())
        except Exception as exc:
            log.debug("Wake-word prediction failed: %s", exc)
            return False

    def _audio_loop(self) -> None:
        frames, silence, active = [], 0, False
        pre_roll = collections.deque(maxlen=6)  # ~480ms pre-roll so first words are never clipped
        last_wake = 0.0
        barge_hits = 0
        noise_floor = float(self.cfg.energy_threshold) * 0.5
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
                    self._stop.set()
                    self._speak_alert_async("Microphone available nahi hai Boss, mic check kar lein.")
                    return
            try:
                raw = self._frames.get(timeout=0.25)
            except queue.Empty:
                if not active and self._state == "listening_command" and not self._in_follow_up_window() and (time.monotonic() - last_wake > 15):
                    self._status("idle_wake_wait", "Waiting for wake word.")
                continue
            pcm = np.frombuffer(raw, dtype=np.int16)
            if pcm.size == 0:
                continue
            if self.tts_is_speaking():
                raw_rms = float(np.sqrt(np.mean(pcm.astype(np.float32) ** 2)))
                barge_thresh = max(1250.0, min(2800.0, noise_floor * 32768.0 * 3.8))
                if self.cfg.barge_in_enabled and raw_rms > barge_thresh:
                    barge_hits += 1
                    if barge_hits >= 2:
                        barge_hits = 0
                        self._barge_in_event.set()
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
                else:
                    barge_hits = 0
                    pre_roll.append(pcm)
                continue
            barge_hits = 0
            if not active:
                if self._wake_detected(pcm):
                    last_wake = time.monotonic()
                    self._follow_up_until = time.monotonic() + max(0.0, float(self.cfg.follow_up_window_sec))
                    self._status("listening_command", "Wake word detected.")
                elif self._state == "listening_command" and not self._in_follow_up_window() and (time.monotonic() - last_wake > 15):
                    # Follow-up window expired silently -> smoothly collapse orb back to wake-wait IDLE
                    self._status("idle_wake_wait", "Waiting for wake word.")
                # Without the wake engine, transcript fallback still requires the wake word (unless in follow-up window).
                if self._wake is not None and not self._in_follow_up_window() and time.monotonic() - last_wake > 15:
                    continue
            rms = float(np.sqrt(np.mean((pcm.astype(np.float32) / 32768.0) ** 2)))
            effective_thresh = min(0.055, max(float(self.cfg.energy_threshold), noise_floor * 2.3))
            if rms >= effective_thresh:
                if not active and pre_roll:
                    frames.extend(pre_roll)
                    pre_roll.clear()
                frames.append(pcm)
                silence = 0
                active = True
                self._status("listening_command", "Capturing speech.")
            elif not active:
                # Slowly calibrate background fan/room noise floor without drifting into loud speech
                if rms < 0.045:
                    noise_floor = (noise_floor * 0.94) + (rms * 0.06)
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

    def _play_sound_cue(self, kind: str) -> None:
        if self.sound_cue_fn:
            try:
                self.sound_cue_fn(kind)
            except Exception:
                pass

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
        wake_prefixes = tuple(dict.fromkeys(
            p for p in (
                wake,
                "hey jarvis", "ok jarvis", "hi jarvis", "hello jarvis",
                "suno jarvis", "yo jarvis", "bhai jarvis", "jarvis",
                "हे जार्विस", "सुनो जार्विस", "ओके जार्विस", "जार्विस",
            ) if p
        ))
        if self._wake is None:
            matched_prefix = next((p for p in wake_prefixes if text.startswith(p)), None)
            if not in_follow_up and matched_prefix is None:
                self._status("idle_wake_wait", "Waiting for wake word.")
                return
            if matched_prefix is not None:
                self._play_sound_cue("wake")
                text = text[len(matched_prefix):].strip(" ,.:!?।")
        elif not in_follow_up and time.monotonic() - last_wake > 15:
            return
        if not text:
            self._follow_up_until = time.monotonic() + max(6.0, float(self.cfg.follow_up_window_sec))
            self._status("listening_command", "Listening...")
            return
        if text in {"stop", "quiet", "silence", "chup", "bas", "ruko", "cancel"}:
            self._barge_in_event.set()
            if self.tts_stop:
                try:
                    self.tts_stop()
                except Exception:
                    pass
            self._follow_up_until = 0.0
            self._status("idle_wake_wait", "Standing by.")
            return
        now = time.monotonic()
        if any(old == text and now - ts < self.cfg.dedup_window_sec for old, ts in self._last_commands):
            return
        self._last_commands.append((text, now))
        self._play_sound_cue("ack")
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
            self._barge_in_event.clear()
            self._last_heard = command
            self._status("processing", "Executing recognized command.")
            cue_timer: Optional[threading.Timer] = None
            if self.tts_speak and self._enabled.is_set():
                cue_timer = threading.Timer(0.38, lambda cmd=command: self._speak_cue_async("thinking", cmd))
                cue_timer.daemon = True
                cue_timer.start()

            stream_q: "queue.Queue[Optional[str]]" = queue.Queue(maxsize=32)
            stream_state = {"started": False}
            stream_thread: Optional[threading.Thread] = None

            def _stream_speaker() -> None:
                # Wait briefly for any in-flight thinking cue so sentences never overlap
                cue_t0 = self._cue_thread
                if cue_t0 and cue_t0.is_alive() and cue_t0 is not threading.current_thread():
                    cue_t0.join(timeout=3.0)
                while True:
                    chunk = stream_q.get()
                    if chunk is None:
                        break
                    if not self._enabled.is_set() or self._stop.is_set() or self._barge_in_event.is_set():
                        continue
                    self._status("speaking", "JARVIS is speaking.")
                    try:
                        if self.tts_speak:
                            self.tts_speak(chunk)
                    except Exception:
                        log.exception("Streaming TTS chunk failed")

            def _on_stream_sentence(sentence: str) -> None:
                nonlocal stream_thread
                clean_s = (sentence or "").strip()
                if not clean_s or not self.tts_speak or not self._enabled.is_set() or self._stop.is_set() or self._barge_in_event.is_set():
                    return
                if cue_timer is not None:
                    cue_timer.cancel()
                if not stream_state["started"]:
                    stream_state["started"] = True
                    stream_thread = threading.Thread(target=_stream_speaker, name="jarvis-stream-tts", daemon=True)
                    stream_thread.start()
                try:
                    stream_q.put(clean_s, timeout=5.0)
                except queue.Full:
                    pass

            try:
                try:
                    reply = self.command_handler(command, on_stream_sentence=_on_stream_sentence)  # type: ignore[call-arg]
                except TypeError:
                    reply = self.command_handler(command)
            except Exception:
                log.exception("Voice command handler failed")
                reply = "Command execute karte waqt error aaya."
            finally:
                if cue_timer is not None:
                    cue_timer.cancel()
                if stream_state["started"]:
                    stream_q.put(None)
            cue_t = self._cue_thread
            if cue_t and cue_t.is_alive() and cue_t is not threading.current_thread():
                cue_t.join(timeout=4.0)
            if stream_thread is not None and stream_thread.is_alive():
                stream_thread.join(timeout=45.0)
            self._last_reply = str(reply or "")[:400]
            if not stream_state["started"] and not self._barge_in_event.is_set() and reply and self.tts_speak and self._enabled.is_set():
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
        self._close_tinyasr()
