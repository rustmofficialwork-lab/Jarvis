import os
import sys
import glob
import math
import re
import time
import wave
import ctypes
import hashlib
import json
import winsound
import threading
import subprocess
from collections import deque

import numpy as np
import sounddevice as sd
from faster_whisper import WhisperModel
from PyQt6.QtCore import Qt, QTimer, QThread, pyqtSignal, QPoint, QPointF
from PyQt6.QtGui import QPainter, QColor, QBrush, QPen, QRadialGradient, QLinearGradient, QAction, QCursor, QPolygonF
from PyQt6.QtWidgets import QApplication, QWidget, QMenu

from agent_engine import run_reflex_route, run_planned_actions

from brain import (
    try_instant_reflex,
    stream_gemma_sentences,
    deduplicate_speech,
    pop_due_timers,
    load_config,
    save_config_value,
    clear_chat_history,
    log_heard_event,
    is_online,
    _llm_action_authorized,
    _execute_llm_action_tags,
    start_background_warmup,
)

RESOURCE_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
if getattr(sys, "frozen", False):
    APP_DATA_DIR = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "JARVIS")
else:
    APP_DATA_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = APP_DATA_DIR
os.makedirs(BASE_DIR, exist_ok=True)
LOG_PATH = os.path.join(BASE_DIR, "jarvis.log")
PHRASE_CACHE_DIR = os.path.join(BASE_DIR, "voice_cues")
os.makedirs(PHRASE_CACHE_DIR, exist_ok=True)
CHIME_WAV_PATH = os.path.join(PHRASE_CACHE_DIR, "thinking_chime.wav")

WHISPER_CONTEXT_PROMPT = (
    "JARVIS voice assistant commands in English, Hindi, and Hinglish. "
    "Examples: Jarvis, open browser; Chrome kholo; YouTube par gaana chalao; "
    "screen dekho; click karo; text likho; kya hai; samjhao; band karo."
)
# Short VAD tail: reduces post-command dead time while retaining a brief pause for natural speech.
END_SPEECH_SILENCE_SEC = 0.65
SHORT_STARTER_SILENCE_SEC = 6.0
FOLLOWUP_STARTER_SILENCE_SEC = 8.0
MAX_RECORD_SEC = 14.0

_winmm = ctypes.windll.winmm
_winmm.mciSendStringW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_void_p]
_winmm.mciSendStringW.restype = ctypes.c_uint


def log_err(msg: str) -> None:
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except Exception:
        pass


def _ensure_thinking_chime() -> None:
    if os.path.exists(CHIME_WAV_PATH):
        return
    try:
        sr = 24000
        dur = 0.13
        t = np.linspace(0.0, dur, int(sr * dur), endpoint=False)
        freq = np.where(t < (dur * 0.5), 540.0, 760.0)
        env = np.sin(np.pi * (t / dur)) ** 1.4
        tone = 0.18 * env * np.sin(2.0 * np.pi * freq * t)
        pcm = np.clip(tone * 32767.0, -32768, 32767).astype(np.int16)
        with wave.open(CHIME_WAV_PATH, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(pcm.tobytes())
    except Exception as e:
        log_err(f"Chime gen skip: {e}")


def play_zero_delay_chime() -> None:
    try:
        if os.path.exists(CHIME_WAV_PATH):
            winsound.PlaySound(CHIME_WAV_PATH, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
    except Exception:
        pass


def stop_zero_delay_chime() -> None:
    try:
        winsound.PlaySound(None, winsound.SND_PURGE)
    except Exception:
        pass


_ensure_thinking_chime()


def clean_and_level_mic(audio_f32: np.ndarray) -> np.ndarray:
    if len(audio_f32) < 4:
        return audio_f32
    centered = audio_f32 - np.mean(audio_f32)
    rms = float(np.sqrt(np.mean(centered ** 2)))
    if rms > 1e-5:
        gain = min(9.5, max(1.0, 0.09 / rms))
        centered = centered * gain
    peak = float(np.max(np.abs(centered)))
    if peak > 0.92:
        centered = centered * (0.92 / peak)
    return centered.astype(np.float32)


def resample_to_16k(audio_f32: np.ndarray, src_sr: int) -> np.ndarray:
    if src_sr == 16000 or len(audio_f32) == 0:
        return audio_f32.astype(np.float32)
    target_len = max(1, int(round(len(audio_f32) * 16000.0 / float(src_sr))))
    x_old = np.linspace(0.0, 1.0, num=len(audio_f32), endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=target_len, endpoint=False)
    return np.interp(x_new, x_old, audio_f32).astype(np.float32)


def init_kokoro_engine():
    try:
        from kokoro_onnx import Kokoro
        onnx_hits = glob.glob(os.path.join(RESOURCE_DIR, "**", "kokoro*.onnx"), recursive=True)
        bin_hits = glob.glob(os.path.join(RESOURCE_DIR, "**", "voices*.bin"), recursive=True)
        if onnx_hits and bin_hits:
            return ("onnx", Kokoro(onnx_hits[0], bin_hits[0]))
    except Exception as e:
        log_err(f"kokoro_onnx init skip: {e}")

    try:
        from kokoro import KPipeline
        return ("torch", KPipeline(lang_code="a"))
    except Exception as e:
        log_err(f"kokoro KPipeline init skip: {e}")

    return ("sapi", None)


def _write_wav_f32(path: str, samples: np.ndarray, sr: int = 24000) -> float:
    if len(samples) == 0:
        return 0.0
    pcm = np.clip(samples * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return len(pcm) / float(sr)


def synthesize_kokoro_wav(engine_tuple, text: str, out_wav: str) -> float:
    clean_txt = (text or "").strip()
    if not clean_txt:
        return 0.0
    voice = str(load_config().get("kokoro_voice", "am_michael")).strip() or "am_michael"
    mode, eng = engine_tuple if isinstance(engine_tuple, tuple) else ("sapi", None)
    has_devanagari = bool(re.search(r"[\u0900-\u097F]", clean_txt))

    try:
        if not has_devanagari and mode == "onnx" and eng is not None:
            samples, sr = eng.create(clean_txt, voice=voice, speed=1.12, lang="en-us")
            return _write_wav_f32(out_wav, np.asarray(samples, dtype=np.float32), int(sr))

        if not has_devanagari and mode == "torch" and eng is not None:
            chunks = []
            for _, _, audio in eng(clean_txt, voice=voice, speed=1.12):
                chunks.append(np.asarray(audio, dtype=np.float32))
            if chunks:
                return _write_wav_f32(out_wav, np.concatenate(chunks), 24000)
    except Exception as e:
        log_err(f"Kokoro synth error: {e}")

    try:
        safe_txt = clean_txt.replace("'", "''")
        safe_wav = out_wav.replace("'", "''")
        ps = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$v = $s.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.Name -like 'hi-*' } | Select-Object -First 1; "
            "if ($v) { $s.SelectVoice($v.VoiceInfo.Name) }; "
            "$s.Rate = 2; "
            f"$s.SetOutputToWaveFile('{safe_wav}'); "
            f"$s.Speak('{safe_txt}'); "
            "$s.Dispose();"
        )
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], timeout=8.0, creationflags=subprocess.CREATE_NO_WINDOW)
        if os.path.exists(out_wav):
            with wave.open(out_wav, "rb") as wf:
                return wf.getnframes() / float(wf.getframerate() or 22050)
    except Exception as e:
        log_err(f"SAPI fallback error: {e}")
    return 0.0


def _play_wav_interruptible(wav_path: str, abort_event: threading.Event | None = None) -> bool:
    if not os.path.exists(wav_path):
        return False
    alias = f"jarvis_{threading.get_ident()}_{int(time.monotonic() * 1000)}"
    try:
        _winmm.mciSendStringW(f'open "{wav_path}" type waveaudio alias {alias}', None, 0, None)
        _winmm.mciSendStringW(f"play {alias}", None, 0, None)
        buf = ctypes.create_unicode_buffer(64)
        while True:
            if abort_event is not None and abort_event.is_set():
                _winmm.mciSendStringW(f"stop {alias}", None, 0, None)
                return False
            _winmm.mciSendStringW(f"status {alias} mode", buf, 64, None)
            if buf.value.strip().lower() != "playing":
                break
            time.sleep(0.03)
        return True
    except Exception as e:
        log_err(f"MCI playback error: {e}")
        return False
    finally:
        try:
            _winmm.mciSendStringW(f"close {alias}", None, 0, None)
        except Exception:
            pass


def speak_kokoro_offline(engine_tuple, text: str, cache_dir: str, abort_event: threading.Event | None = None) -> bool:
    clean_txt = (text or "").strip()
    if not clean_txt:
        return True
    if abort_event is not None and abort_event.is_set():
        return False

    voice = str(load_config().get("kokoro_voice", "am_michael")).strip() or "am_michael"
    use_cache = len(clean_txt) <= 85
    if use_cache:
        h = hashlib.md5(f"{voice}:{clean_txt}".encode("utf-8")).hexdigest()[:12]
        wav_path = os.path.join(cache_dir, f"cue_{h}.wav")
        if not os.path.exists(wav_path):
            dur = synthesize_kokoro_wav(engine_tuple, clean_txt, wav_path)
            if dur <= 0.05:
                return False
        return _play_wav_interruptible(wav_path, abort_event)

    tmp_wav = os.path.join(BASE_DIR, f"temp_tts_{os.getpid()}_{int(time.monotonic() * 1000)}.wav")
    try:
        dur = synthesize_kokoro_wav(engine_tuple, clean_txt, tmp_wav)
        if dur <= 0.05:
            return False
        return _play_wav_interruptible(tmp_wav, abort_event)
    finally:
        try:
            if os.path.exists(tmp_wav):
                os.remove(tmp_wav)
        except Exception:
            pass


def _run_qwen_multi_step_plan(task: str):
    """Use local Qwen only for clearly multi-step requests; tools remain allowlisted."""
    if not load_config().get("autopilot_enabled", True):
        return None
    if not re.search(r"\b(and then|then|after that|phir|fir|uske baad|aur phir|saath mein)\b", task, re.I):
        return None

    def planner(user_task):
        import local_llm
        response = local_llm.chat(
            messages=[
                {"role": "system", "content": (
                    "You are JARVIS task planner. Return ONLY a JSON object with key actions, "
                    "an array of at most 4 objects containing type and payload strings. "
                    "Allowed types: TIMER, OPEN, CLOSE, SEARCH, YOUTUBE, FIND, TYPE, CLICK, SYS, REMEMBER. "
                    "Do not invent user intent. Split only explicit requested actions. "
                    "For SYS payload use only: vol_up, vol_down, mute, play_pause, next, prev, "
                    "screenshot, minimize, lock, new_tab, close_tab, scroll_down. "
                    "No shell, code, scripts, URLs except search query, or unsupported tools. "
                    "If no clear actions, return {\"actions\":[]}."
                )},
                {"role": "user", "content": user_task[:1800]},
            ],
            options={"temperature": 0.0, "num_predict": 220},
            response_format={"type": "json_object"},
        )
        content = response["message"]["content"]
        data = json.loads(content)
        return data.get("actions") if isinstance(data, dict) else None

    def executor(action_type, payload):
        if action_type == "SYS" and payload.casefold() not in {
            "vol_up", "vol_down", "mute", "play_pause", "next", "prev",
            "screenshot", "minimize", "lock", "new_tab", "close_tab", "scroll_down",
        }:
            return ""
        _spoken, confirmation = _execute_llm_action_tags(
            f"[{action_type}:{payload}]", task
        )
        if not confirmation:
            return ""
        failed_prefixes = ("could not", "couldn't", "i couldn't", "i could not", "unable to", "failed", "was not found")
        if any(part.strip().casefold().startswith(failed_prefixes)
               for part in re.split(r"(?<=[.!?])\s+", confirmation) if part.strip()):
            return ""
        return confirmation

    result = run_planned_actions(
        task, planner, _llm_action_authorized, executor, max_steps=4
    )
    if result.get("status") == "done":
        return {"reply": " ".join(result.get("results", [])) or "Requested steps completed."}
    if result.get("status") in {"execution_error", "verification_failed"}:
        completed = " ".join(result.get("results", []))
        detail = result.get("error", "step could not be verified")
        return {"reply": (completed + " " if completed else "") +
                f"I stopped because the next action could not be verified: {detail}."}
    return None


class BrainWorker(QThread):
    state_change = pyqtSignal(str, int)
    finished = pyqtSignal(bool, bool, int)

    def __init__(self, user_text: str, kokoro_engine, phrase_cache_dir: str, abort_speech_event: threading.Event, turn_id: int):
        super().__init__()
        self.user_text = user_text
        self.kokoro_engine = kokoro_engine
        self.phrase_cache_dir = phrase_cache_dir
        self.abort_speech_event = abort_speech_event
        self.turn_id = turn_id

    def run(self):
        # Keep network probing off the critical path for deterministic PC commands.
        # The online indicator can be refreshed after the quick local action and speech.
        online_now = False
        try:
            cleaned = deduplicate_speech(self.user_text)
            route_outcome = run_reflex_route(
                cleaned, lambda text: try_instant_reflex(text, True)
            )
            instant_result = route_outcome.get("result") if route_outcome.get("status") == "handled" else None
            if route_outcome.get("status") == "error":
                log_err(f"Agent route error: {route_outcome.get('error', 'unknown error')}")
                # The action may have partially completed before an exception.
                # Do not send it to the LLM fallback, which could repeat the side effect.
                instant_result = {
                    "reply": "I couldn't verify that action, so I stopped to avoid repeating it."
                }
            if instant_result is None:
                try:
                    planned_result = _run_qwen_multi_step_plan(cleaned)
                    if planned_result is not None:
                        instant_result = planned_result
                except Exception as plan_exc:
                    log_err(f"Qwen planner fallback: {type(plan_exc).__name__}: {plan_exc}")
            if instant_result is not None:
                rep = instant_result.get("reply", "Done.")
                log_heard_event(self.user_text, f"[INSTANT] {rep}")
                if self.abort_speech_event.is_set():
                    self.finished.emit(False, False, self.turn_id)
                    return
                self.state_change.emit("speaking", self.turn_id)
                speak_kokoro_offline(
                    self.kokoro_engine,
                    rep,
                    self.phrase_cache_dir,
                    self.abort_speech_event
                )
                online_now = is_online(0.35)
                self.finished.emit(online_now, not self.abort_speech_event.is_set(), self.turn_id)
                return

            # Do not spend a network-probe timeout before the first response token.
            # Backend selection performs its own bounded connectivity check.
            play_zero_delay_chime()
            log_heard_event(self.user_text, "[LLM_STREAM]")
            spoke_any = False
            sentence_stream = stream_gemma_sentences(cleaned)
            try:
                for sentence in sentence_stream:
                    if self.abort_speech_event.is_set():
                        break
                    if not spoke_any:
                        stop_zero_delay_chime()
                        self.state_change.emit("speaking", self.turn_id)
                        spoke_any = True
                    speak_kokoro_offline(
                        self.kokoro_engine,
                        sentence,
                        self.phrase_cache_dir,
                        self.abort_speech_event
                    )
            finally:
                # Closing the generator releases the local model's streaming lock
                # immediately when the user interrupts the current response.
                close_stream = getattr(sentence_stream, "close", None)
                if callable(close_stream):
                    close_stream()
            online_now = is_online(0.35)
            self.finished.emit(online_now, spoke_any and (not self.abort_speech_event.is_set()), self.turn_id)
        except Exception as e:
            log_err(f"BrainWorker error: {e}")
            self.finished.emit(online_now, False, self.turn_id)


class AlertWorker(QThread):
    state_change = pyqtSignal(str, int)
    finished = pyqtSignal(int)

    def __init__(self, message: str, kokoro_engine, phrase_cache_dir: str, abort_speech_event: threading.Event, turn_id: int):
        super().__init__()
        self.message = message
        self.kokoro_engine = kokoro_engine
        self.phrase_cache_dir = phrase_cache_dir
        self.abort_speech_event = abort_speech_event
        self.turn_id = turn_id

    def run(self):
        try:
            self.state_change.emit("alert", self.turn_id)
            speak_kokoro_offline(self.kokoro_engine, self.message, self.phrase_cache_dir, self.abort_speech_event)
        finally:
            self.finished.emit(self.turn_id)


class JarvisOrb(QWidget):
    audio_level_sig = pyqtSignal(float)
    wake_detected_sig = pyqtSignal()
    recording_done_sig = pyqtSignal(object, int)
    barge_in_sig = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Jarvis")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        # Larger floating orb; keep the same single-orb interface and interactions.
        self.resize(144, 144)

        self.cfg = load_config()
        pos = self.cfg.get("orb_pos")
        if isinstance(pos, list) and len(pos) == 2:
            self.move(int(pos[0]), int(pos[1]))
        else:
            screen = QApplication.primaryScreen().availableGeometry()
            self.move(screen.width() - 160, screen.height() - 170)

        self.state = "idle"
        self._is_followup_listen = False
        self.online_mode = is_online(0.35)
        self.audio_level = 0.0
        self.phase = 0.0
        self.turn_id = 0
        self.speaking_start_time = 0.0
        self._drag_offset: QPoint | None = None
        self._moved_during_drag = False

        self.abort_speech_event = threading.Event()
        self._workers: list[QThread] = []
        self.is_recording = False
        self.record_chunks: list[np.ndarray] = []
        self.record_start_ts = 0.0
        self.last_voice_ts = 0.0
        self.speech_started = False
        self.noise_floor, self.speech_threshold, self._last_timer_check = 135.0, 245.0, 0.0

        self.audio_level_sig.connect(self._on_audio_level)
        self.wake_detected_sig.connect(self._on_wake_word)
        self.recording_done_sig.connect(self._on_recording_done)
        self.barge_in_sig.connect(self._on_barge_in)

        for old_tmp in glob.glob(os.path.join(BASE_DIR, "temp_tts_*.wav")) + glob.glob(os.path.join(BASE_DIR, "temp_stream_*.wav")):
            try:
                os.remove(old_tmp)
            except Exception:
                pass

        self.kokoro_engine = init_kokoro_engine()
        self.whisper_model = None
        self.asr_error = ""
        try:
            size = self.cfg.get("whisper_model", "tiny")
            whisper_path = os.path.join(RESOURCE_DIR, "models", f"whisper-{size}")
            whisper_source = whisper_path if os.path.isdir(whisper_path) else size
            whisper_cache = os.path.join(APP_DATA_DIR, "models", "whisper-cache")
            self.whisper_model = WhisperModel(
                whisper_source,
                device="cpu",
                compute_type="int8",
                cpu_threads=4,
                download_root=whisper_cache,
            )
        except Exception as e:
            self.asr_error = str(e)
            log_err(f"Whisper initialization failed; voice transcription unavailable: {e}")
        self.oww_model = None
        try:
            from openwakeword.model import Model as OwwModel
            self.oww_model = OwwModel(wakeword_models=["hey_jarvis"], inference_framework="onnx")
        except Exception as e:
            log_err(f"Wake word optional skip: {e}")

        self._stop_mic = threading.Event()
        self.mic_available = False
        self._mic_thread = threading.Thread(target=self._mic_loop, daemon=True)
        self._mic_thread.start()

        self.anim_timer = QTimer(self)
        self.anim_timer.timeout.connect(self._tick)
        self.anim_timer.start(33)

        QTimer.singleShot(250, lambda: self._announce_startup())

    def _new_abort_event(self):
        """Give each turn its own event so a new turn cannot revive an old reply."""
        self.abort_speech_event.set()
        self.abort_speech_event = threading.Event()

    def _keep_worker(self, worker: QThread):
        # Destroying a running QThread crashes Qt, so hold it until it stops.
        self._workers = [w for w in self._workers if w.isRunning()] + [worker]

    def _announce_startup(self):
        self.turn_id += 1
        tid = self.turn_id
        self._new_abort_event()
        self.alert_worker = AlertWorker("Jarvis started.", self.kokoro_engine, PHRASE_CACHE_DIR, self.abort_speech_event, tid)
        self.alert_worker.state_change.connect(self._set_state)
        self.alert_worker.finished.connect(self._on_alert_done)
        self._keep_worker(self.alert_worker)
        self.alert_worker.start()

    def _set_state(self, new_state: str, tid: int):
        if tid != self.turn_id:
            return
        self.state = new_state
        if new_state in ("speaking", "alert"):
            self.speaking_start_time = time.monotonic()

    def _on_audio_level(self, lvl: float):
        self.audio_level = lvl

    def _on_wake_word(self):
        if self.whisper_model is not None and self.state == "idle" and not self.is_recording:
            self.start_listening(use_pre_buffer=True)

    def _on_barge_in(self):
        if self.state in ("speaking", "alert"):
            self.abort_speech_event.set()
            stop_zero_delay_chime()
            self.start_listening(use_pre_buffer=True)

    def start_listening(self, use_pre_buffer: bool = True):
        if self.whisper_model is None:
            self.state = "idle"
            log_err("Listening request ignored: Whisper speech recognition is unavailable.")
            return
        self.turn_id += 1
        self.abort_speech_event.set()
        stop_zero_delay_chime()
        self.state = "listening"
        self.record_chunks = list(self._pre_buffer) if (use_pre_buffer and hasattr(self, "_pre_buffer")) else []
        self.record_start_ts = time.monotonic()
        self.last_voice_ts = self.record_start_ts
        self.speech_started = False
        self.is_recording = True

    def stop_listening_and_process(self):
        if not self.is_recording:
            return
        self.is_recording = False
        chunks = list(self.record_chunks)
        self.record_chunks.clear()
        self.state = "thinking"
        tid = self.turn_id
        threading.Thread(target=self._transcribe_worker, args=(chunks, self._mic_sr, tid), daemon=True).start()

    def _transcribe_worker(self, chunks: list[np.ndarray], src_sr: int, tid: int):
        if tid != self.turn_id or not chunks:
            self.recording_done_sig.emit("", tid)
            return
        try:
            if self.whisper_model is None:
                self.recording_done_sig.emit("", tid)
                return
            raw_i16 = np.concatenate(chunks)
            audio_f32 = raw_i16.astype(np.float32) / 32768.0
            audio_16k = clean_and_level_mic(resample_to_16k(audio_f32, src_sr))
            if len(audio_16k) < 3200:
                self.recording_done_sig.emit("", tid)
                return
            segments, _ = self.whisper_model.transcribe(
                audio_16k,
                language=None,
                beam_size=1,
                best_of=1,
                vad_filter=False,
                condition_on_previous_text=False,
                initial_prompt=WHISPER_CONTEXT_PROMPT,
            )
            text = " ".join(seg.text.strip() for seg in segments).strip()
            self.recording_done_sig.emit(text, tid)
        except Exception as e:
            log_err(f"Whisper error: {e}")
            self.recording_done_sig.emit("", tid)

    def _on_recording_done(self, text: str, tid: int):
        if tid != self.turn_id:
            return
        if not text or len(text) < 2:
            self.state = "idle"
            self._is_followup_listen = False
            return
        self._new_abort_event()
        self.brain_worker = BrainWorker(text, self.kokoro_engine, PHRASE_CACHE_DIR, self.abort_speech_event, tid)
        self.brain_worker.state_change.connect(self._set_state)
        self.brain_worker.finished.connect(self._on_brain_done)
        self._keep_worker(self.brain_worker)
        self.brain_worker.start()

    def _on_brain_done(self, online_now: bool, _spoke: bool, tid: int):
        if tid != self.turn_id:
            return
        self.online_mode = online_now
        self.state = "idle"
        self._is_followup_listen = False

    def _on_alert_done(self, tid: int):
        if tid == self.turn_id and self.state == "alert":
            self.state = "idle"
        self._is_followup_listen = False

    def _mic_loop(self):
        while not self._stop_mic.is_set():
            self._mic_sr = 16000
            oww_buf = np.zeros(0, dtype=np.int16)
            try:
                dev = sd.query_devices(kind="input")
                self._mic_sr = int(dev.get("default_samplerate", 16000))
                block = max(512, int(self._mic_sr * 0.04))
                pre_blocks = max(4, int(0.85 / 0.04))
                self._pre_buffer = deque(maxlen=pre_blocks)
                with sd.InputStream(samplerate=self._mic_sr, channels=1, dtype="int16", blocksize=block) as stream:
                    self.mic_available = True
                    while not self._stop_mic.is_set():
                        data, _ = stream.read(block)
                        mono = data[:, 0].copy()
                        self._pre_buffer.append(mono)

                        rms = float(np.sqrt(np.mean(mono.astype(np.float32) ** 2)))
                        norm_lvl = min(1.0, rms / 2400.0)
                        self.audio_level_sig.emit(norm_lvl)
                        now = time.monotonic()

                        if self.state in ("speaking", "alert") and (now - self.speaking_start_time) > 0.65:
                            if rms > max(2600.0, self.speech_threshold * 6.5):
                                self.barge_in_sig.emit()
                                continue

                        if self.is_recording:
                            self.record_chunks.append(mono)
                            if rms > self.speech_threshold:
                                self.speech_started = True
                                self.last_voice_ts = now
                            silence_limit = END_SPEECH_SILENCE_SEC if self.speech_started else (FOLLOWUP_STARTER_SILENCE_SEC if getattr(self, "_is_followup_listen", False) else SHORT_STARTER_SILENCE_SEC)
                            if (now - self.last_voice_ts) >= silence_limit or (now - self.record_start_ts) >= MAX_RECORD_SEC:
                                if self.speech_started:
                                    self.stop_listening_and_process()
                                else:
                                    # Whisper invents text from silence, which could run a command.
                                    self.is_recording = False
                                    self.record_chunks.clear()
                                    self.state = "idle"
                            continue

                        if self.state == "idle":
                            self.noise_floor = 0.94 * self.noise_floor + 0.06 * min(rms, 600.0)
                            self.speech_threshold = max(115.0, self.noise_floor * 1.45)

                            if self.oww_model is not None and self.cfg.get("wake_word_enabled", True):
                                pcm_16k = (resample_to_16k(mono.astype(np.float32) / 32768.0, self._mic_sr) * 32767.0).astype(np.int16)
                                oww_buf = np.concatenate([oww_buf, pcm_16k])
                                while len(oww_buf) >= 1280:
                                    frame = oww_buf[:1280]
                                    oww_buf = oww_buf[1280:]
                                    preds = self.oww_model.predict(frame)
                                    if preds.get("hey_jarvis", 0.0) > 0.55:
                                        self.oww_model.reset()
                                        oww_buf = np.zeros(0, dtype=np.int16)
                                        self.wake_detected_sig.emit()
                                        break
            except Exception as e:
                self.mic_available = False
                self.is_recording = False
                self.record_chunks.clear()
                self.state = "idle"
                log_err(f"Mic stream unavailable; retrying in 2s: {e}")
                if not self._stop_mic.is_set():
                    self._stop_mic.wait(2.0)

    def _tick(self):
        self.phase += 0.12
        now = time.monotonic()
        if (now - self._last_timer_check) >= 1.0:
            self._last_timer_check = now
            if self.state == "idle" and not self.is_recording:
                due = pop_due_timers()
                if due:
                    self.turn_id += 1
                    tid = self.turn_id
                    self._new_abort_event()
                    self.alert_worker = AlertWorker(" ".join(due), self.kokoro_engine, PHRASE_CACHE_DIR, self.abort_speech_event, tid)
                    self.alert_worker.state_change.connect(self._set_state)
                    self.alert_worker.finished.connect(self._on_alert_done)
                    self._keep_worker(self.alert_worker)
                    self.alert_worker.start()

        mic_status = "Mic ready" if self.mic_available else "Mic unavailable; retrying"
        speech_status = "Speech recognition ready" if self.whisper_model is not None else "Speech recognition unavailable"
        wake_status = (
            "Wake word ready"
            if self.oww_model is not None and self.cfg.get("wake_word_enabled", True)
            else "Wake word unavailable or disabled"
        )
        tip = (
            f"Jarvis • {self.state.capitalize()} ({'Online' if self.online_mode else 'Offline'})"
            f" • {mic_status} • {speech_status} • {wake_status}"
        )
        if self.toolTip() != tip:
            self.setToolTip(tip)
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        cx, cy = self.width() / 2.0, self.height() / 2.0
        now = self.phase
        listening = self.state == "listening"
        thinking = self.state == "thinking"
        speaking = self.state == "speaking"
        active = listening or thinking or speaking or self.state == "alert"

        # A restrained glass orb: one fine rim, soft halo and a clean centre.
        level = min(1.0, max(0.0, self.audio_level * 1.35)) if listening else 0.0
        breathe = math.sin(now * (2.0 if active else 0.85)) * (1.8 if active else 1.0)
        radius = 37.0 + breathe + level * 3.0
        cyan = QColor(0, 218, 255)
        halo = QRadialGradient(cx, cy, radius + 17.0)
        halo.setColorAt(0.0, QColor(0, 190, 255, 58 if active else 38))
        halo.setColorAt(0.62, QColor(0, 110, 235, 24))
        halo.setColorAt(1.0, QColor(0, 70, 180, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(halo))
        p.drawEllipse(QPointF(cx, cy), radius + 17.0, radius + 17.0)

        # Single subtle outer outline and a bright, narrow glass rim.
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(0, 145, 225, 72), 1.0))
        p.drawEllipse(QPointF(cx, cy), radius + 5.0, radius + 5.0)
        rim = QLinearGradient(cx - radius, cy - radius, cx + radius, cy + radius)
        rim.setColorAt(0.0, QColor(120, 240, 255, 235))
        rim.setColorAt(0.45, QColor(0, 190, 255, 245))
        rim.setColorAt(1.0, QColor(0, 105, 220, 220))
        p.setPen(QPen(QBrush(rim), 2.6 if active else 2.1))
        p.drawEllipse(QPointF(cx, cy), radius, radius)

        # Deep-blue glass body with a soft top-left reflection.
        body = QRadialGradient(cx - 12.0, cy - 15.0, radius * 1.65)
        body.setColorAt(0.0, QColor(16, 70, 120, 248))
        body.setColorAt(0.52, QColor(3, 29, 65, 252))
        body.setColorAt(0.82, QColor(0, 14, 40, 255))
        body.setColorAt(1.0, QColor(0, 7, 24, 255))
        p.setBrush(QBrush(body))
        p.setPen(QPen(QColor(115, 225, 255, 125), 0.9))
        p.drawEllipse(QPointF(cx, cy), radius - 2.0, radius - 2.0)

        reflection = QRadialGradient(cx - 13.0, cy - 20.0, radius * 0.75)
        reflection.setColorAt(0.0, QColor(185, 250, 255, 105))
        reflection.setColorAt(0.38, QColor(65, 190, 245, 35))
        reflection.setColorAt(1.0, QColor(0, 120, 220, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(reflection))
        p.drawEllipse(QPointF(cx - 9.0, cy - 11.0), radius * 0.62, radius * 0.47)

        # Minimal five-bar voice mark. Listening reacts to microphone level;
        # speaking/thinking use a gentle independent motion.
        heights = []
        for i, base in enumerate((10.0, 19.0, 27.0, 19.0, 10.0)):
            if listening:
                motion = level * (8.0 + (i % 2) * 3.0)
                variation = math.sin(now * 5.0 + i * 1.25) * (2.0 + level * 3.0)
            elif speaking or thinking or self.state == "alert":
                motion = 4.0
                variation = math.sin(now * (4.0 if speaking else 2.4) + i * 1.1) * 5.0
            else:
                motion = 0.0
                variation = 0.0
            heights.append(max(7.0, base + motion + variation))

        bar_gap = 8.2
        bar_width = 3.8
        total_width = bar_width * 5 + bar_gap * 4
        left = cx - total_width / 2.0
        for i, height in enumerate(heights):
            x = left + i * (bar_width + bar_gap)
            y = cy - height / 2.0
            bar_color = QColor(105, 239, 255, 245)
            p.setPen(QPen(bar_color, bar_width, Qt.PenStyle.SolidLine,
                          Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(x, y), QPointF(x, y + height))

    def mousePressEvent(self, event):
        self._is_followup_listen = False
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self._moved_during_drag = False
        elif event.button() == Qt.MouseButton.RightButton:
            self._show_context_menu()

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            new_pos = event.globalPosition().toPoint() - self._drag_offset
            if (new_pos - self.pos()).manhattanLength() > 4:
                self._moved_during_drag = True
            self.move(new_pos)

    def toggle_listening(self):
        """Single-click listening toggle; never starts a second capture over an active turn."""
        self._is_followup_listen = False
        if self.is_recording:
            # The second click ends capture and processes the captured speech.
            self.stop_listening_and_process()
            return
        if self.state == "listening":
            self.state = "idle"
            self.record_chunks.clear()
            self.is_recording = False
            return
        if self.state in ("thinking", "speaking", "alert"):
            # A click interrupts the current response; the next click starts capture.
            self.turn_id += 1
            self.abort_speech_event.set()
            stop_zero_delay_chime()
            self.state = "idle"
            return
        self.start_listening(use_pre_buffer=True)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            if self._moved_during_drag:
                save_config_value("orb_pos", [self.x(), self.y()])
            else:
                self.toggle_listening()
            self._drag_offset = None

    def _show_context_menu(self):
        menu = QMenu(self)
        act_listen = QAction("Listen Now", self)
        act_listen.triggered.connect(lambda: self.start_listening(use_pre_buffer=True))
        menu.addAction(act_listen)

        ww_on = bool(self.cfg.get("wake_word_enabled", True))
        act_ww = QAction(f"Wake Word ('Hey Jarvis'): {'ON' if ww_on else 'OFF'}", self)
        def _toggle_ww():
            nxt = not bool(self.cfg.get("wake_word_enabled", True))
            self.cfg["wake_word_enabled"] = nxt
            save_config_value("wake_word_enabled", nxt)
        act_ww.triggered.connect(_toggle_ww)
        menu.addAction(act_ww)

        autopilot_on = bool(self.cfg.get("autopilot_enabled", True))
        act_autopilot = QAction(f"Multi-step Autopilot: {'ON' if autopilot_on else 'OFF'}", self)
        def _toggle_autopilot():
            nxt = not bool(self.cfg.get("autopilot_enabled", True))
            self.cfg["autopilot_enabled"] = nxt
            save_config_value("autopilot_enabled", nxt)
        act_autopilot.triggered.connect(_toggle_autopilot)
        menu.addAction(act_autopilot)

        act_clear = QAction("Clear Chat Memory", self)
        act_clear.triggered.connect(clear_chat_history)
        menu.addAction(act_clear)

        act_quit = QAction("Exit Jarvis", self)
        act_quit.triggered.connect(self._shutdown)
        menu.addAction(act_quit)

        menu.exec(QCursor.pos())

    def _shutdown(self):
        self._stop_mic.set()
        self.abort_speech_event.set()
        stop_zero_delay_chime()
        for worker in self._workers:
            worker.wait(1500)
        QApplication.quit()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    orb = JarvisOrb()
    orb.show()
    # Warm the local Qwen backend off the UI thread; failures are logged.
    start_background_warmup()
    sys.exit(app.exec())