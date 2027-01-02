"""Multilingual Voice Engine for JARVIS v5.9.1 with graceful cross-platform fallbacks."""
from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import List, Optional

from config import JarvisConfig

log = logging.getLogger(__name__)


def _safe_print(msg: str) -> None:
    if sys.stdout is None:
        return
    try:
        print(msg, flush=True)
    except (OSError, AttributeError, ValueError):
        pass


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


class _PersistentWinAudioPlayer:
    """Keep one hidden Windows STA MediaPlayer host warm so every sentence starts in ~60ms."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen] = None

    def _ensure_started(self) -> bool:
        if os.name != "nt" or not shutil.which("powershell"):
            return False
        if self._proc is not None and self._proc.poll() is None:
            return True
        ps = (
            "Add-Type -AssemblyName presentationCore; "
            "$m = New-Object System.Windows.Media.MediaPlayer; "
            "[Console]::Out.WriteLine('READY'); [Console]::Out.Flush(); "
            "while (($line = [Console]::In.ReadLine()) -ne $null) { "
            "  if ($line -eq 'EXIT') { break }; "
            "  if ($line -eq 'STOP') { $m.Stop(); $m.Close(); continue }; "
            "  if (-not (Test-Path -LiteralPath $line)) { [Console]::Out.WriteLine('ERR'); [Console]::Out.Flush(); continue }; "
            "  try { "
            "    $m.Open((New-Object System.Uri($line))); $m.Volume = 1.0; $m.Play(); "
            "    $w = 0; while (-not $m.NaturalDuration.HasTimeSpan -and $w -lt 45) { Start-Sleep -Milliseconds 50; $w++ }; "
            "    if (-not $m.NaturalDuration.HasTimeSpan) { $m.Close(); [Console]::Out.WriteLine('ERR'); [Console]::Out.Flush(); continue }; "
            "    $t = 0; while ($m.Position -lt $m.NaturalDuration.TimeSpan -and $t -lt 600) { "
            "      Start-Sleep -Milliseconds 40; $t++ "
            "    }; "
            "    $m.Stop(); $m.Close(); [Console]::Out.WriteLine('DONE'); [Console]::Out.Flush() "
            "  } catch { $m.Close(); [Console]::Out.WriteLine('ERR'); [Console]::Out.Flush() } "
            "}"
        )
        try:
            self._proc = subprocess.Popen(
                ["powershell", "-STA", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=0x08000000,
            )
            assert self._proc.stdout is not None
            ready = self._proc.stdout.readline().strip()
            if ready == "READY":
                return True
        except Exception:
            pass
        self.close()
        return False

    def play(self, mp3_path: Path, stop_event: threading.Event, timeout: float = 45.0) -> bool:
        with self._lock:
            if not self._ensure_started():
                return False
            proc = self._proc
            if proc is None or proc.stdin is None or proc.stdout is None:
                return False
            try:
                proc.stdin.write(str(mp3_path.resolve()) + "\n")
                proc.stdin.flush()
            except OSError:
                self.close()
                return False

            result_holder: List[str] = []

            def _reader() -> None:
                try:
                    line = proc.stdout.readline() if proc.stdout else ""
                    result_holder.append(line.strip())
                except Exception:
                    result_holder.append("ERR")

            rt = threading.Thread(target=_reader, daemon=True)
            rt.start()
            deadline = time.monotonic() + timeout
            while rt.is_alive():
                if stop_event.is_set() or time.monotonic() >= deadline:
                    self.close()
                    return True
                rt.join(timeout=0.04)
            return bool(result_holder and result_holder[0] == "DONE")

    def close(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=1.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass


class VoiceEngine:
    def __init__(self, config: JarvisConfig):
        self.config = config
        self.speaking = False
        self.last_error: str = ""
        self._stop_event = threading.Event()
        self._speak_lock = threading.Lock()
        self._proc_lock = threading.Lock()
        self._active_proc: Optional[subprocess.Popen] = None
        self._win_player = _PersistentWinAudioPlayer()
        self._pyttsx_engine = None

    def stop_speaking(self) -> None:
        """Barge-in interrupt: stops ongoing TTS/audio playback immediately."""
        self._stop_event.set()
        self.speaking = False
        self._win_player.close()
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

    def shutdown(self) -> None:
        """Release warm audio playback workers cleanly on exit."""
        self.stop_speaking()

    def _synthesize_edge_mp3(self, text: str) -> Optional[Path]:
        """Synthesize one text chunk to a temporary MP3 file via edge-tts (male neural voice)."""
        try:
            import edge_tts  # type: ignore
        except ImportError:
            return None
        tmp_mp3 = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tf:
                tmp_mp3 = Path(tf.name)

            async def _synth() -> None:
                from config import ensure_male_tts_voice
                selected_voice = ensure_male_tts_voice(self.config.tts_voice)
                if re.search(r"[\u0900-\u097F]", text) and not selected_voice.lower().startswith("hi-"):
                    selected_voice = "hi-IN-MadhurNeural"
                comm = edge_tts.Communicate(text, selected_voice, rate="+8%", pitch="-6Hz")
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
            if tmp_mp3.exists() and tmp_mp3.stat().st_size > 0:
                return tmp_mp3
        except Exception as exc:
            logging.getLogger("jarvis.voice").warning("edge-tts failed (falling back): %s", exc)
        if tmp_mp3 is not None:
            tmp_mp3.unlink(missing_ok=True)
        return None

    def _play_mp3_file(self, mp3_path: Path) -> bool:
        if self._stop_event.is_set():
            return True
        if os.name == "nt":
            if self._win_player.play(mp3_path, self._stop_event):
                return True
        player_cmd = _find_audio_player_cmd(mp3_path)
        if not player_cmd:
            return False
        return self._run_player_interruptible(player_cmd)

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
        """Speak text sentence-by-sentence with concurrent next-sentence MP3 prefetching."""
        chunks = split_sentences(clean_for_speech(text), max_chunk_chars=max_chunk_chars)
        spoken = 0
        if not chunks:
            return 0
        self._stop_event.clear()
        speak_is_overridden = getattr(self.speak, "__func__", None) is not VoiceEngine.speak
        if not self.config.voice_enabled or len(chunks) == 1 or speak_is_overridden:
            for chunk in chunks:
                if self._stop_event.is_set():
                    break
                self.speak(chunk, blocking=True)
                spoken += 1
            return spoken

        # Pipeline synthesis of chunk N+1 while chunk N is playing for gapless movie-speed delivery
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(self._synthesize_edge_mp3, c) for c in chunks]
            for chunk, fut in zip(chunks, futures):
                mp3_path: Optional[Path] = None
                try:
                    if self._stop_event.is_set():
                        continue
                    mp3_path = fut.result(timeout=20.0)
                    if self._stop_event.is_set():
                        continue
                    if mp3_path is None:
                        self.speak(chunk, blocking=True)
                        spoken += 1
                        continue
                    with self._speak_lock:
                        self.speaking = True
                        try:
                            played = self._play_mp3_file(mp3_path)
                            if not played and not self._stop_event.is_set():
                                if not self._try_native_tts(chunk):
                                    _safe_print(f"[JARVIS] {chunk}")
                            spoken += 1
                        finally:
                            self.speaking = False
                except Exception:
                    if not self._stop_event.is_set():
                        self.speak(chunk, blocking=True)
                        spoken += 1
                finally:
                    if mp3_path is not None:
                        mp3_path.unlink(missing_ok=True)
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
        tmp_mp3 = self._synthesize_edge_mp3(text)
        if tmp_mp3 is None:
            return False
        try:
            return self._play_mp3_file(tmp_mp3)
        finally:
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
