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
except (ImportError, OSError):
    sd = None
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
    groq_api_key: str = ""
    barge_in_enabled: bool = True
    dedup_window_sec: float = 4.0
    energy_threshold: float = 0.012
    silence_frames: int = 11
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
        """Report cloud-first voice prerequisites without opening the microphone."""
        return {
            **self.get_status(),
            "dependencies": {
                "numpy": np is not None,
                "sounddevice": sd is not None,
                "speech_recognition": sr is not None,
                "groq_whisper_api": bool(self.cfg.groq_api_key),
            },
            "models_loaded": self._models_loaded,
            "microphone_open": self._stream is not None,
            "initialization_errors": list(self._initialization_errors),
            "note": "Cloud-first voice mode (Groq Whisper API + SpeechRecognition fallback); no local STT models required.",
        }

    def _load_models(self) -> None:
        if self._models_loaded:
            return
        self._initialization_errors.clear()
        pref = self.cfg.stt_provider.lower()
        if self.cfg.allow_online_stt and self.cfg.groq_api_key and pref in {"auto", "groq_whisper", "groq", "whisper"}:
            self._backend = "groq-whisper-api"
        elif self.cfg.allow_online_stt and pref in {"auto", "online", "google", "groq_whisper", "groq", "whisper"} and self._online_recognizer is not None:
            self._backend = "online-google"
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
            except Exception as exc:
                log.warning("Voice cue callback failed (%s): %s", kind, exc)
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
            except Exception as exc:
                log.debug("Audio stream stop failed: %s", exc)
            try:
                stream.close()
            except Exception as exc:
                log.debug("Audio stream close failed: %s", exc)

    def _transcribe(self, pcm):
        if self.cfg.allow_online_stt and self.cfg.groq_api_key and self._backend == "groq-whisper-api":
            import tempfile, wave
            try:
                from core.http_client import upload_multipart_json
                with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                    tmp_path = Path(tmp.name)
                try:
                    with wave.open(str(tmp_path), "wb") as wf:
                        wf.setnchannels(1)
                        wf.setsampwidth(2)
                        wf.setframerate(self.cfg.sample_rate)
                        wf.writeframes(pcm.tobytes())
                    fields = {"model": "whisper-large-v3-turbo"}
                    if self.cfg.language_mode == "hi":
                        fields["language"] = "hi"
                    elif self.cfg.language_mode == "en":
                        fields["language"] = "en"
                    data = upload_multipart_json(
                        "https://api.groq.com/openai/v1/audio/transcriptions",
                        fields=fields,
                        file_field="file",
                        file_path=tmp_path,
                        headers={"Authorization": f"Bearer {self.cfg.groq_api_key}"},
                        timeout=15.0,
                    )
                    text = str(data.get("text", "")).strip()
                    if text:
                        return text
                finally:
                    tmp_path.unlink(missing_ok=True)
            except Exception as exc:
                log.warning("Groq Whisper API failed, falling back: %s", exc)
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
        except Exception as exc:
            log.debug("Wake-word prediction failed: %s", exc)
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
                    self._stop.set()
                    self._speak_alert_async("Microphone available nahi hai Boss, mic check kar lein.")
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
        wake_prefixes = tuple(dict.fromkeys(
            p for p in (wake, "hey jarvis", "ok jarvis", "hi jarvis", "hello jarvis", "jarvis", "हे जार्विस", "जार्विस") if p
        ))
        if self._wake is None:
            matched_prefix = next((p for p in wake_prefixes if text.startswith(p)), None)
            if not in_follow_up and matched_prefix is None:
                self._status("idle_wake_wait", "Waiting for wake word.")
                return
            if matched_prefix is not None:
                text = text[len(matched_prefix):].strip(" ,.:!?।")
        elif not in_follow_up and time.monotonic() - last_wake > 15:
            return
        if not text:
            self._status("listening_command", "Wake word accepted; waiting for command.")
            return
        if text in {"stop", "quiet", "silence", "chup", "bas", "ruko", "cancel"}:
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
                cue_timer = threading.Timer(0.65, lambda: self._speak_cue_async("thinking"))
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
