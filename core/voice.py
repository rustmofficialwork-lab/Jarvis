"""Multilingual Voice Engine for JARVIS v5.9.1 with graceful cross-platform fallbacks."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import math
import os

log = logging.getLogger(__name__)
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path
from typing import List, Optional

from config import JarvisConfig


def _safe_print(msg: str) -> None:
    if sys.stdout is None:
        return
    try:
        print(msg, flush=True)
    except (OSError, AttributeError, ValueError):
        pass


def _compute_audio_signature(wav_path: Path, bins: int = 16) -> Optional[List[float]]:
    """Lightweight spectral-energy voice profile using pure Python stdlib (WAV PCM16)."""
    try:
        with wave.open(str(wav_path), "rb") as wf:
            n_channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            frames = wf.readframes(wf.getnframes())
        if sampwidth != 2 or not frames:
            return None
        even_len = (len(frames) // 2) * 2
        samples = list(struct.unpack("<" + "h" * (even_len // 2), frames[:even_len]))
        if n_channels > 1:
            samples = samples[::n_channels]
        if len(samples) < bins * 8:
            return None
        chunk_len = max(1, len(samples) // bins)
        profile: List[float] = []
        for i in range(bins):
            seg = samples[i * chunk_len : (i + 1) * chunk_len]
            if not seg:
                profile.append(0.0)
                continue
            rms = math.sqrt(sum(s * s for s in seg) / len(seg))
            zcr = sum(1 for a, b in zip(seg, seg[1:]) if (a >= 0) != (b >= 0)) / max(1, len(seg))
            profile.append(rms)
            profile.append(zcr * 10000.0)
        norm = math.sqrt(sum(v * v for v in profile)) or 1.0
        return [round(v / norm, 6) for v in profile]
    except Exception:
        return None


def _cosine_similarity(a: List[float], b: List[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (na * nb)


class VoiceBiometrics:
    def __init__(self, data_dir: Path, enabled: bool = False, pin: str = ""):
        self.profile_path = Path(data_dir) / "voice_prints" / "owner.json"
        self.enabled = enabled
        self.pin_hash = hashlib.sha256(pin.encode("utf-8")).hexdigest() if pin else ""

    def enroll_wav(self, wav_path: Path) -> bool:
        sig = _compute_audio_signature(Path(wav_path))
        if not sig:
            return False
        self.profile_path.parent.mkdir(parents=True, exist_ok=True)
        self.profile_path.write_text(json.dumps({"signature": sig}), encoding="utf-8")
        return True

    def verify_wav(self, wav_path: Path, threshold: float = 0.82) -> bool:
        if not self.enabled:
            return True
        if not self.profile_path.exists():
            return False
        try:
            stored = json.loads(self.profile_path.read_text(encoding="utf-8")).get("signature", [])
        except (OSError, json.JSONDecodeError):
            return False
        cand = _compute_audio_signature(Path(wav_path))
        if not cand:
            return False
        return _cosine_similarity(stored, cand) >= threshold

    def verify_pin(self, entered_pin: str) -> bool:
        if not self.pin_hash or not isinstance(entered_pin, str) or not entered_pin:
            return False
        cand = hashlib.sha256(entered_pin.encode("utf-8")).hexdigest()
        return hmac.compare_digest(self.pin_hash, cand)


def _find_audio_player_cmd(mp3_path: Path) -> Optional[List[str]]:
    if os.name == "nt":
        safe_path = str(mp3_path).replace("'", "''")
        ps_cmd = (
            "Add-Type -AssemblyName presentationCore; "
            "$p=New-Object System.Windows.Media.MediaPlayer; "
            f"$p.Open((New-Object System.Uri('{safe_path}'))); "
            "$p.Volume = 1.0; $p.Play(); "
            "$w=0; while(-not $p.NaturalDuration.HasTimeSpan -and $w -lt 40){Start-Sleep -Milliseconds 100; $w++}; "
            "if(-not $p.NaturalDuration.HasTimeSpan){ $p.Close(); exit 1 }; "
            "$t=0; while($p.Position -lt $p.NaturalDuration.TimeSpan -and $t -lt 600){Start-Sleep -Milliseconds 100; $t++}; "
            "$p.Close()"
        )
        return ["powershell", "-STA", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_cmd]
    if sys.platform == "darwin" and shutil.which("afplay"):
        return ["afplay", str(mp3_path)]
    for candidate in (
        ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", str(mp3_path)],
        ["mpg123", "-q", str(mp3_path)],
        ["mpv", "--no-video", "--really-quiet", str(mp3_path)],
        ["cvlc", "--play-and-exit", "--quiet", str(mp3_path)],
    ):
        if shutil.which(candidate[0]):
            return candidate
    return None


class VoiceEngine:
    def __init__(self, config: JarvisConfig):
        self.config = config
        self.speaking = False
        self.last_error: str = ""
        self._stop_event = threading.Event()
        self._speak_lock = threading.Lock()
        self._proc_lock = threading.Lock()
        self._active_proc: Optional[subprocess.Popen] = None
        self.biometrics = VoiceBiometrics(
            data_dir=config.data_dir,
            enabled=config.biometrics_enabled,
            pin=config.sensitive_pin,
        )
        self._pyttsx_engine = None

    def stop_speaking(self) -> None:
        """Barge-in interrupt: stops ongoing TTS/audio playback immediately."""
        self._stop_event.set()
        self.speaking = False
        with self._proc_lock:
            proc = self._active_proc
            self._active_proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        if self._pyttsx_engine is not None:
            try:
                self._pyttsx_engine.stop()
            except Exception:
                pass

    def speak(self, text: str, blocking: bool = True) -> None:
        raw = (text or "").strip()
        if not raw:
            return
        spoken_text = clean_for_speech(raw)
        self._stop_event.clear()

        def _worker() -> None:
            with self._speak_lock:
                self.speaking = True
                try:
                    if self.config.voice_enabled and spoken_text and not self._stop_event.is_set():
                        if self._try_edge_tts(spoken_text):
                            return
                        if self._try_native_tts(spoken_text):
                            return
                    _safe_print(f"[JARVIS] {raw}")
                finally:
                    self.speaking = False

        if blocking:
            _worker()
        else:
            threading.Thread(target=_worker, daemon=True).start()

    def speak_stream(self, text: str, max_chunk_chars: int = 180) -> int:
        """Speak text sentence-by-sentence, halting immediately if interrupted.

        Returns the number of chunks dispatched to speak().
        """
        chunks = split_sentences(clean_for_speech(text), max_chunk_chars=max_chunk_chars)
        spoken = 0
        if not chunks:
            return 0
        self._stop_event.clear()
        for chunk in chunks:
            if self._stop_event.is_set():
                break
            self.speak(chunk, blocking=True)
            spoken += 1
        return spoken

    def _run_player_interruptible(self, cmd: List[str], timeout: float = 60.0) -> bool:
        kwargs: dict = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if os.name == "nt":
            kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
        try:
            proc = subprocess.Popen(cmd, **kwargs)
        except OSError:
            return False
        with self._proc_lock:
            self._active_proc = proc
        deadline = time.monotonic() + timeout
        interrupted = False
        try:
            while proc.poll() is None:
                if self._stop_event.is_set() or time.monotonic() >= deadline:
                    interrupted = True
                    try:
                        proc.terminate()
                        proc.wait(timeout=1.5)
                    except Exception:
                        try:
                            proc.kill()
                        except Exception:
                            pass
                    break
                time.sleep(0.05)
            return True if interrupted else (proc.returncode == 0)
        finally:
            with self._proc_lock:
                if self._active_proc is proc:
                    self._active_proc = None

    def _try_edge_tts(self, text: str) -> bool:
        try:
            import edge_tts  # type: ignore
        except ImportError:
            return False
        tmp_mp3 = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tf:
                tmp_mp3 = Path(tf.name)
            player_cmd = _find_audio_player_cmd(tmp_mp3)
            if not player_cmd:
                return False

            async def _synth() -> None:
                from config import ensure_male_tts_voice
                selected_voice = ensure_male_tts_voice(self.config.tts_voice)
                if re.search(r"[\u0900-\u097F]", text) and not selected_voice.lower().startswith("hi-"):
                    selected_voice = "hi-IN-MadhurNeural"
                comm = edge_tts.Communicate(text, selected_voice, rate="+6%", pitch="-6Hz")
                await comm.save(str(tmp_mp3))

            try:
                asyncio.get_running_loop()
                loop_running = True
            except RuntimeError:
                loop_running = False
            if loop_running:
                err_holder: List[BaseException] = []
                def _run_loop() -> None:
                    try:
                        asyncio.run(_synth())
                    except BaseException as exc:
                        err_holder.append(exc)
                t = threading.Thread(target=_run_loop, daemon=True)
                t.start()
                t.join(timeout=30.0)
                if err_holder:
                    raise err_holder[0]
            else:
                asyncio.run(_synth())
            if self._stop_event.is_set():
                return True
            return self._run_player_interruptible(player_cmd)
        except Exception as exc:
            logging.getLogger("jarvis.voice").warning("edge-tts failed (falling back): %s", exc)
            return False
        finally:
            if tmp_mp3 is not None:
                tmp_mp3.unlink(missing_ok=True)

    def _try_native_tts(self, text: str) -> bool:
        """Zero-dependency OS-native offline TTS fallback (macOS say, Linux espeak-ng/spd-say, Windows SAPI)."""
        if self._stop_event.is_set():
            return False
        cmd: Optional[List[str]] = None
        if sys.platform == "darwin" and shutil.which("say"):
            cmd = ["say", text]
        elif sys.platform.startswith("linux"):
            if shutil.which("espeak-ng"):
                voice_lang = "hi" if re.search(r"[\u0900-\u097F]", text) else "en-in"
                cmd = ["espeak-ng", "-v", voice_lang, text]
            elif shutil.which("spd-say"):
                cmd = ["spd-say", "--wait", text]
        elif os.name == "nt" and shutil.which("powershell"):
            safe = text.replace("'", "''")
            ps = (
                "Add-Type -AssemblyName System.Speech; "
                "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                "$m=$s.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Gender -eq [System.Speech.Synthesis.VoiceGender]::Male "
                "-and $_.VoiceInfo.Name -match 'David|Mark|George|Ravi|Richard|James|Sean|Daniel|Hemant|Prabhat|Madhur|Guy|Ryan' "
                "-and $_.VoiceInfo.Name -notmatch 'Zira|Heera|Neerja|Swara|Aria|Jenny|Hazel|Susan|Kalpana' } | Select-Object -First 1; "
                "if (-not $m) { exit 2 }; "
                "$s.SelectVoice($m.VoiceInfo.Name); $s.Rate = 1; "
                f"$s.Speak('{safe}')"
            )
            cmd = ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps]
        if not cmd:
            return False
        return self._run_player_interruptible(cmd, timeout=45.0)

    def matches_wake_word(self, transcript: str) -> bool:
        wake = (self.config.wake_word or "jarvis").strip().lower()
        low = (transcript or "").lower()
        if re.search(rf"\b{re.escape(wake)}\b", low):
            return True
        if wake == "jarvis":
            if re.search(r"\b(?:hey|ok|hello|suno)\s+jarvis\b", low):
                return True
            if "जार्विस" in (transcript or ""):
                return True
        return False

    def strip_wake_word(self, transcript: str) -> str:
        text = (transcript or "").strip()
        wake = (self.config.wake_word or "jarvis").strip().lower()
        pat = rf"^(?:(?:hey|ok)[\s,]+)?{re.escape(wake)}\b[\s,:.-]*"
        stripped = re.sub(pat, "", text, flags=re.IGNORECASE)
        return stripped if stripped != text else text

    def transcribe_file(self, audio_path: Path) -> str:
        """Transcribe a 16 kHz mono WAV audio file locally using offline TinyASR (pytinyasr)."""
        path = Path(audio_path)
        if not path.exists():
            return ""
        try:
            import pytinyasr  # type: ignore
        except (ImportError, OSError) as exc:
            self.last_error = f"TinyASR (pytinyasr) not installed: {exc}"
            log.warning(self.last_error)
            return ""

        lang_mode = str(getattr(self.config, "voice_language_mode", "hinglish") or "hinglish").strip().lower()
        cache_dir = Path(getattr(self.config, "data_dir", Path("."))) / "models" / "tinyasr"
        context = "JARVIS, Hey JARVIS, Boss, YouTube, Chrome, WhatsApp, Notepad, Dashboard"
        threads = max(1, min(4, os.cpu_count() or 2))

        if lang_mode in {"hi", "hindi"}:
            target_lang = "hi"
        elif lang_mode in {"en", "english"}:
            target_lang = "en"
        else:
            target_lang = "en"
            try:
                with pytinyasr.LanguageDetector.from_pretrained(threads=min(2, threads), cache_dir=cache_dir) as lid:
                    det = lid.detect(str(path), ["en", "hi"])
                    if det and getattr(det, "language", "") == "hi" and float(getattr(det, "probability", 0.0)) >= 0.55:
                        target_lang = "hi"
            except Exception as exc:
                log.debug("TinyASR LID detection skipped: %s", exc)

        try:
            with pytinyasr.Model.from_pretrained(target_lang, threads=threads, cache_dir=cache_dir) as model:
                res = model.transcribe(str(path), target_lang, context=context)
                text = str(getattr(res, "text", "") or "").strip()
            if text:
                self.last_error = ""
            return text
        except Exception as exc:
            self.last_error = f"TinyASR transcription failed: {exc}"
            log.warning(self.last_error)
            return ""

# Keep the original public voice module as the import surface for both TTS and
# real-time microphone control. Audio capture stays isolated to avoid coupling
# the existing VoiceEngine implementation to optional microphone dependencies.
from core.realtime_voice import RealtimeVoiceController, VoiceConfig  # noqa: E402


def clean_for_speech(text: str) -> str:
    """Strip markdown, code blocks, raw URLs, and robotic symbols so TTS sounds natural."""
    s = str(text or "").strip()
    if not s:
        return ""
    # Replace fenced code blocks with a brief natural spoken cue
    s = re.sub(r"```[\s\S]*?```", " code screen par ready hai. ", s)
    # Convert markdown links [label](url) -> label
    s = re.sub(r"\[([^\]]+)\]\((?:https?://[^)]+)\)", r"\1", s)
    # Drop raw http/https URLs
    s = re.sub(r"https?://\S+", "", s)
    # Remove markdown headings, bold/italic markers, inline backticks, and leading bullet dashes
    s = re.sub(r"(?m)^\s*#{1,6}\s*", "", s)
    s = re.sub(r"(?m)^\s*[-*•]\s+", "", s)
    s = re.sub(r"[*_`~]+", "", s)
    # Turn pipe separators into natural pauses
    s = s.replace(" | ", ", ").replace("|", ", ")
    # Collapse repeated punctuation & whitespace
    s = re.sub(r"\(\s*\)", "", s)
    s = re.sub(r"\s+([,.!?।])", r"\1", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def split_sentences(text: str, max_chunk_chars: int = 180) -> List[str]:
    """Split response text into natural speakable sentence chunks for streaming TTS."""
    clean = re.sub(r"\s+", " ", (text or "")).strip()
    if not clean:
        return []
    parts = [p.strip() for p in re.split(r"(?<=[.!?।])\s+", clean) if p.strip()]
    chunks: List[str] = []
    for part in parts:
        if len(part) <= max_chunk_chars:
            chunks.append(part)
        else:
            # Break overly long sentences on commas/semicolons for snappy start.
            sub_parts = [s.strip() for s in re.split(r"(?<=[,;:])\s+", part) if s.strip()]
            buf = ""
            for sp in sub_parts:
                if not buf:
                    buf = sp
                elif len(buf) + 1 + len(sp) <= max_chunk_chars:
                    buf = f"{buf} {sp}"
                else:
                    chunks.append(buf)
                    buf = sp
            if buf:
                chunks.append(buf)
    return chunks
