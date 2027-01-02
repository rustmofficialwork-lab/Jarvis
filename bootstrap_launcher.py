"""Small Windows first-run launcher for JARVIS.

The installer ships this launcher and JARVIS source only. On first run this
launcher provisions a private Python runtime and installs the app dependencies.
"""
from __future__ import annotations

import base64
from collections import deque
import ctypes
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from typing import Callable

PYTHON_VERSION = "3.11.9"
PYTHON_INSTALLER_URL = (
    "https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe"
)
APP_DIR = Path(sys.executable).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))
LOG_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "JARVIS" / "logs"
LOG_PATH = LOG_DIR / "setup.log"
SETUP_HUD = None
_SPEECH_LOCK = threading.Lock()
RUNTIME_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "JARVIS" / "runtime"
DOWNLOAD_CACHE_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "JARVIS" / "downloads"
MARKER = RUNTIME_DIR / ".jarvis-dependencies.json"


def _safe_print(text: str = "", end: str = "\n") -> None:
    if sys.stdout is None:
        return
    try:
        print(text, end=end, flush=True)
    except (OSError, AttributeError, ValueError):
        pass


def say(message: str) -> None:
    line = f"[JARVIS SETUP] {message}"
    _safe_print(line)
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a", encoding="utf-8") as log:
            log.write(line + "\n")
    except OSError:
        pass


def update_setup_status(label: str, state: str = "THINKING") -> None:
    """Update the live floating orb wing with the exact active setup step."""
    if SETUP_HUD is None:
        return
    try:
        SETUP_HUD.set_state(state, label=label)
    except Exception:
        pass


def start_setup_orb() -> None:
    """Show the existing holographic orb while the private runtime is prepared."""
    global SETUP_HUD
    if "--headless" in sys.argv or "--self-test" in sys.argv or "--command" in sys.argv:
        return
    try:
        from core.hud import FloatingHUD
        SETUP_HUD = FloatingHUD(enabled=True)
        if SETUP_HUD.start():
            SETUP_HUD.set_state("THINKING", label="Initializing...")
            say("System is preparing. Please wait...")
    except Exception as exc:
        say(f"Setup orb could not start: {exc}")


def stop_setup_orb() -> None:
    global SETUP_HUD
    if SETUP_HUD is not None:
        try:
            SETUP_HUD.stop()
        except Exception:
            pass
        SETUP_HUD = None


def _speak_male_once(text: str, python_exe: Path | None = None) -> None:
    """Speak a short setup milestone using Neural Male JARVIS voice or strict Male SAPI (never female)."""
    if os.name != "nt" or "--self-test" in sys.argv or "--headless" in sys.argv or "--command" in sys.argv:
        return
    clean = (text or "").strip().replace('"', " ").replace("'", " ")
    if not clean:
        return
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    with _SPEECH_LOCK:
        # 1. Preferred: Neural Male JARVIS voice via installed edge-tts (en-IN-PrabhatNeural)
        if python_exe is not None and python_exe.is_file():
            tts_code = (
                "import asyncio, os, subprocess, sys, tempfile, edge_tts; "
                "msg = sys.argv[1]; "
                "f = tempfile.NamedTemporaryFile(suffix='.mp3', delete=False); "
                "p = f.name; f.close(); "
                "asyncio.run(edge_tts.Communicate(msg, 'en-IN-PrabhatNeural', rate='+6%', pitch='-6Hz').save(p)); "
                "sp = p.replace(\"'\", \"''\"); "
                "ps = \"Add-Type -AssemblyName presentationCore; $m=New-Object System.Windows.Media.MediaPlayer; "
                "$m.Open((New-Object System.Uri('\" + sp + \"'))); $m.Volume=1.0; $m.Play(); "
                "$w=0; while(-not $m.NaturalDuration.HasTimeSpan -and $w -lt 40){Start-Sleep -Milliseconds 100; $w++}; "
                "if(-not $m.NaturalDuration.HasTimeSpan){$m.Close(); exit 1}; "
                "$t=0; while($m.Position -lt $m.NaturalDuration.TimeSpan -and $t -lt 300){Start-Sleep -Milliseconds 100; $t++}; "
                "$m.Close()\"; "
                "rc = subprocess.run(['powershell', '-STA', '-NoProfile', '-NonInteractive', '-WindowStyle', 'Hidden', '-Command', ps], "
                "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=0x08000000).returncode; "
                "os.unlink(p) if os.path.exists(p) else None; "
                "raise SystemExit(rc)"
            )
            try:
                res = subprocess.run(
                    [str(python_exe), "-c", tts_code, clean],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=20,
                    check=False,
                    creationflags=flags,
                )
                if res.returncode == 0:
                    return
            except Exception:
                pass

        # 2. Offline fallback: strict male-name allowlist on Windows SAPI (never female)
        script = (
            "Add-Type -AssemblyName System.Speech; "
            "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$m=$s.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Gender -eq [System.Speech.Synthesis.VoiceGender]::Male "
            "-and $_.VoiceInfo.Name -match 'David|Mark|George|Ravi|Richard|James|Sean|Daniel|Hemant|Prabhat|Madhur|Guy|Ryan' "
            "-and $_.VoiceInfo.Name -notmatch 'Zira|Heera|Neerja|Swara|Aria|Jenny|Hazel|Susan|Kalpana' } | Select-Object -First 1; "
            "if (-not $m) { exit 0 }; "
            "$s.SelectVoice($m.VoiceInfo.Name); $s.Rate = 1; "
            f"$s.Speak('{clean}')"
        )
        try:
            subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", script],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15,
                check=False,
                creationflags=flags,
            )
        except Exception:
            pass


def speak_setup(text: str, python_exe: Path | None = None, block: bool = False) -> None:
    """Announce a first-run setup milestone in JARVIS Male voice without blocking downloads."""
    if os.name != "nt" or "--self-test" in sys.argv or "--headless" in sys.argv or "--command" in sys.argv:
        return
    if block:
        _speak_male_once(text, python_exe=python_exe)
    else:
        threading.Thread(target=_speak_male_once, args=(text, python_exe), daemon=True).start()


def announce_ready(python_exe: Path | None = None) -> None:
    """Announce readiness using Neural Male JARVIS voice (en-IN-PrabhatNeural), never female."""
    if os.name != "nt" or "--self-test" in sys.argv or "--headless" in sys.argv:
        return
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    # 1. Preferred: Neural Male JARVIS voice via installed edge-tts (PrabhatNeural)
    if python_exe is not None and python_exe.is_file():
        tts_code = (
            "import asyncio, os, subprocess, tempfile, edge_tts; "
            "f = tempfile.NamedTemporaryFile(suffix='.mp3', delete=False); "
            "p = f.name; f.close(); "
            "asyncio.run(edge_tts.Communicate('System ready. JARVIS is online.', 'en-IN-PrabhatNeural', rate='+6%', pitch='-6Hz').save(p)); "
            "sp = p.replace(\"'\", \"''\"); "
            "ps = \"Add-Type -AssemblyName presentationCore; $m=New-Object System.Windows.Media.MediaPlayer; "
            "$m.Open((New-Object System.Uri('\" + sp + \"'))); $m.Volume=1.0; $m.Play(); "
            "$w=0; while(-not $m.NaturalDuration.HasTimeSpan -and $w -lt 40){Start-Sleep -Milliseconds 100; $w++}; "
            "if(-not $m.NaturalDuration.HasTimeSpan){$m.Close(); exit 1}; "
            "$t=0; while($m.Position -lt $m.NaturalDuration.TimeSpan -and $t -lt 300){Start-Sleep -Milliseconds 100; $t++}; "
            "$m.Close()\"; "
            "rc = subprocess.run(['powershell', '-STA', '-NoProfile', '-NonInteractive', '-WindowStyle', 'Hidden', '-Command', ps], "
            "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=0x08000000).returncode; "
            "os.unlink(p) if os.path.exists(p) else None; "
            "raise SystemExit(rc)"
        )
        try:
            res = subprocess.run(
                [str(python_exe), "-c", tts_code],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=20,
                check=False,
                creationflags=flags,
            )
            if res.returncode == 0:
                return
        except Exception:
            pass

    # 2. Offline fallback: strict male-name allowlist on Windows SAPI (never female)
    script = (
        "Add-Type -AssemblyName System.Speech; "
        "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "$m=$s.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Gender -eq [System.Speech.Synthesis.VoiceGender]::Male "
        "-and $_.VoiceInfo.Name -match 'David|Mark|George|Ravi|Richard|James|Sean|Daniel|Hemant|Prabhat|Madhur|Guy|Ryan' "
        "-and $_.VoiceInfo.Name -notmatch 'Zira|Heera|Neerja|Swara|Aria|Jenny|Hazel|Susan|Kalpana' } | Select-Object -First 1; "
        "if (-not $m) { exit 0 }; "
        "$s.SelectVoice($m.VoiceInfo.Name); $s.Rate = 1; "
        "$s.Speak('System ready. JARVIS is online.')"
    )
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", script],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
            check=False,
            creationflags=flags,
        )
    except Exception:
        pass


def show_error(message: str) -> None:
    say("ERROR: " + message)
    # CI smoke tests must return a failing exit code rather than wait for UI.
    if "--self-test" in sys.argv:
        return
    try:
        ctypes.windll.user32.MessageBoxW(
            None, message, "JARVIS setup failed", 0x10 | 0x1000
        )
    except Exception:
        pass


def download(
    url: str,
    destination: Path,
    max_retries: int = 5,
    on_progress: Callable[[int], None] | None = None,
) -> None:
    """Download with persistent HTTP Range resume and automatic retry backoff."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    part = destination.with_suffix(destination.suffix + ".part")

    # Skip completely if already downloaded and non-empty (> 10 MB for Python installer).
    if destination.exists() and destination.stat().st_size > 10 * 1024 * 1024:
        say(f"Already downloaded: {destination.name} (skipping re-download).")
        if on_progress is not None:
            on_progress(100)
        return

    last_exc: Exception | None = None
    last_reported = -1
    for attempt in range(1, max_retries + 1):
        try:
            existing = part.stat().st_size if part.exists() else 0
            headers = {"User-Agent": "JARVIS-FirstRun-Setup/5.9"}
            if existing > 0:
                headers["Range"] = f"bytes={existing}-"
                say(f"Resuming download from {existing // (1024 * 1024)} MB (attempt {attempt}/{max_retries})...")
            request = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(request, timeout=90) as response:
                status = getattr(response, "status", 200)
                if status == 206 and existing > 0:
                    mode = "ab"
                    done = existing
                    remaining = int(response.headers.get("Content-Length", "0") or 0)
                    total = existing + remaining if remaining else 0
                else:
                    mode = "wb"
                    done = 0
                    total = int(response.headers.get("Content-Length", "0") or 0)
                with part.open(mode) as output:
                    while True:
                        chunk = response.read(512 * 1024)
                        if not chunk:
                            break
                        output.write(chunk)
                        done += len(chunk)
                        if total:
                            percent = min(100, int(done * 100 / total))
                            _safe_print(f"\r[JARVIS SETUP] Downloading Python: {percent}%", end="")
                            if on_progress is not None and (percent - last_reported >= 2 or percent == 100):
                                last_reported = percent
                                on_progress(percent)
            if total:
                _safe_print()
            part.replace(destination)
            return
        except Exception as exc:
            last_exc = exc
            if attempt < max_retries:
                wait_sec = min(20, 3 * attempt)
                say(f"Download hiccup ({exc}); retrying automatically in {wait_sec}s (attempt {attempt}/{max_retries})...")
                time.sleep(wait_sec)
            else:
                _safe_print()
    if last_exc is not None:
        raise last_exc


def run_checked(
    command: list[str],
    label: str,
    timeout: int = 1800,
    env: dict[str, str] | None = None,
    on_line: Callable[[str], None] | None = None,
) -> None:
    say(label)
    say("Command: " + subprocess.list2cmdline(command))
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    tail = deque(maxlen=120)
    run_env = dict(os.environ if env is None else env)
    run_env.setdefault("PYTHONUTF8", "1")
    run_env.setdefault("PIP_NO_INPUT", "1")
    with LOG_PATH.open("a", encoding="utf-8") as log:
        log.write(f"\n--- {label} ---\n")
        process = subprocess.Popen(
            command,
            cwd=str(APP_DIR),
            env=run_env,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            bufsize=1,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        assert process.stdout is not None
        for line in process.stdout:
            _safe_print(line, end="")
            log.write(line)
            log.flush()
            tail.append(line)
            if on_line is not None:
                try:
                    on_line(line)
                except Exception:
                    pass
        try:
            return_code = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            raise RuntimeError(f"{label} timed out after {timeout} seconds.")
    if return_code:
        raise RuntimeError(
            f"{label} failed (exit {return_code}).\n{''.join(tail)[-7000:]}\nFull log: {LOG_PATH}"
        )


def requirements_fingerprint() -> str:
    digest = hashlib.sha256()
    for name in ("requirements.txt", "requirements-optional.txt"):
        path = APP_DIR / name
        if path.exists():
            digest.update(name.encode("utf-8"))
            digest.update(path.read_bytes())
    return digest.hexdigest()


def _resolve_runtime_python() -> Path:
    venv_py = RUNTIME_DIR / "Scripts" / "python.exe"
    return venv_py if venv_py.is_file() else (RUNTIME_DIR / "python.exe")


def _resolve_runtime_pythonw(fallback_python: Path) -> Path:
    for cand in (RUNTIME_DIR / "Scripts" / "pythonw.exe", RUNTIME_DIR / "pythonw.exe"):
        if cand.is_file():
            return cand
    return fallback_python


def _python_supports_jarvis(python_exe: Path) -> bool:
    """Return True if python_exe runs cleanly and is Python 3.10+."""
    if not python_exe.is_file():
        return False
    try:
        r = subprocess.run(
            [str(python_exe), "-c", "import sys; assert sys.version_info >= (3, 10)"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return r.returncode == 0
    except Exception:
        return False


def _core_deps_installed(python_exe: Path) -> bool:
    """Verify required runtime dependencies actually import in python_exe."""
    if not python_exe.is_file():
        return False
    try:
        r = subprocess.run(
            [str(python_exe), "-c", "import PIL, edge_tts, pystray, numpy, sounddevice, pytinyasr"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=20,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return r.returncode == 0
    except Exception:
        return False


def _runtime_is_ready() -> Path | None:
    """Return ready runtime python.exe if marker matches and core deps import cleanly."""
    python = _resolve_runtime_python()
    if not python.is_file() or not MARKER.exists():
        return None
    try:
        marker = json.loads(MARKER.read_text(encoding="utf-8"))
        if (
            marker.get("python") == PYTHON_VERSION
            and marker.get("requirements") == requirements_fingerprint()
            and _core_deps_installed(python)
        ):
            return python
    except Exception:
        pass
    return None


def find_existing_python() -> Path | None:
    """Find an already-installed Python 3.10+ to avoid unnecessary re-downloads."""
    candidates: list[Path] = []
    for name in ("python", "python3"):
        found = shutil.which(name)
        if found:
            candidates.append(Path(found))
    local_app = Path(os.environ.get("LOCALAPPDATA", Path.home()))
    for ver in ("Python313", "Python312", "Python311", "Python310"):
        candidates.append(local_app / "Programs" / "Python" / ver / "python.exe")
        candidates.append(Path(f"C:/{ver}/python.exe"))
        candidates.append(Path(f"C:/Program Files/{ver}/python.exe"))
    seen: set[str] = set()
    for cand in candidates:
        key = str(cand).lower()
        if key in seen:
            continue
        seen.add(key)
        # Skip the Microsoft Store stub (0-byte alias) and our own private runtime.
        if "windowsapps" in key or str(RUNTIME_DIR).lower() in key:
            continue
        if _python_supports_jarvis(cand):
            return cand
    return None


def _ensure_pip(python_exe: Path) -> None:
    try:
        r = subprocess.run(
            [str(python_exe), "-m", "pip", "--version"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=20,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if r.returncode == 0:
            return
    except Exception:
        pass
    run_checked([str(python_exe), "-m", "ensurepip", "--upgrade"], "Bootstrapping pip inside JARVIS runtime", 180)


def _on_pip_line(line: str) -> None:
    """Translate live pip output into crisp human-readable HUD orb status labels."""
    low = (line or "").lower()
    if "downloading" in low or "collecting" in low:
        if "pytinyasr" in low or "tinyasr" in low:
            update_setup_status("TinyASR Voice...")
        elif "edge_tts" in low or "edge-tts" in low:
            update_setup_status("Neural Voice...")
        elif "pillow" in low:
            update_setup_status("HUD Graphics...")
        elif "sounddevice" in low or "numpy" in low:
            update_setup_status("Audio Engine...")
        elif "pystray" in low:
            update_setup_status("System Tray...")
        elif "httpx" in low or "cryptography" in low or "keyring" in low:
            update_setup_status("AI & Security...")
        elif "psutil" in low or "mss" in low or "pypdf" in low:
            update_setup_status("Vision & Docs...")
    elif "installing collected packages" in low:
        update_setup_status("Installing...")


def _stop_running_jarvis_runtime(runtime_dir: Path | None = None) -> None:
    """Safely terminate ONLY processes running from JARVIS's private runtime folder (never other Python apps)."""
    if os.name != "nt":
        return
    target_dir = str((runtime_dir or RUNTIME_DIR).resolve()).rstrip("\\") + "\\"
    escaped = target_dir.replace("'", "''")
    ps = (
        f"$p = '{escaped}'; "
        "Get-CimInstance Win32_Process | Where-Object { "
        "$_.ExecutablePath -and $_.ExecutablePath.StartsWith($p, [System.StringComparison]::OrdinalIgnoreCase) "
        "} | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
    )
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        time.sleep(0.6)
    except Exception:
        pass


def _clear_or_retire_runtime_dir(runtime_dir: Path | None = None) -> None:
    """Remove stale runtime directory, or rename it out of the way if Windows/AV still holds a lock."""
    target = runtime_dir or RUNTIME_DIR
    # Clean up any previously retired runtime folders best-effort
    try:
        if target.parent.exists():
            for old in target.parent.glob(f"{target.name}.old.*"):
                shutil.rmtree(old, ignore_errors=True)
    except Exception:
        pass

    if not target.exists():
        return

    _stop_running_jarvis_runtime(target)
    for attempt in range(3):
        shutil.rmtree(target, ignore_errors=True)
        if not target.exists():
            return
        time.sleep(0.5 * (attempt + 1))

    # Fallback: atomically rename the locked directory aside so fresh venv creation always succeeds
    retired = target.parent / f"{target.name}.old.{int(time.time())}"
    try:
        target.rename(retired)
        say(f"Retired locked runtime folder to {retired.name} before creating fresh environment.")
    except OSError as exc:
        say(f"Could not rename locked runtime folder ({exc}); retrying cleanup...")
        _stop_running_jarvis_runtime(target)
        shutil.rmtree(target, ignore_errors=True)


def provision_runtime() -> Path:
    fingerprint = requirements_fingerprint()
    ready = _runtime_is_ready()
    if ready is not None:
        say("Dependencies are already up to date.")
        return ready

    RUNTIME_DIR.parent.mkdir(parents=True, exist_ok=True)
    DOWNLOAD_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    update_setup_status("Initializing...")
    speak_setup("Namaste Boss. Main apna system setup kar raha hoon, zaroori modules download ho rahe hain, bas thoda wait kijiye.")

    # Stop any older running JARVIS private runtime before recreating venv or upgrading loaded DLLs via pip
    _stop_running_jarvis_runtime(RUNTIME_DIR)

    # 1. Reuse existing working private runtime in-place (avoids venv path breakage & WinError 5 replace failures)
    target_python = _resolve_runtime_python()
    if not _python_supports_jarvis(target_python):
        _clear_or_retire_runtime_dir(RUNTIME_DIR)
        existing_py = find_existing_python()
        if existing_py is not None:
            update_setup_status("Python Setup...")
            say(f"Found existing Python at {existing_py} — creating isolated JARVIS environment...")
            run_checked(
                [str(existing_py), "-m", "venv", str(RUNTIME_DIR)],
                "Creating isolated JARVIS Python environment",
                300,
            )
            target_python = _resolve_runtime_python()
        else:
            RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
            installer = DOWNLOAD_CACHE_DIR / f"python-{PYTHON_VERSION}-amd64.exe"
            update_setup_status("Python 0%")
            speak_setup("Python runtime download kar raha hoon, zyada time nahi lagega.")
            say(f"Downloading private Python {PYTHON_VERSION} (includes pip and Tk support)...")
            download(
                PYTHON_INSTALLER_URL,
                installer,
                on_progress=lambda pct: update_setup_status(f"Python {pct}%"),
            )
            update_setup_status("Installing Python")
            install = subprocess.run(
                [
                    str(installer), "/quiet", "InstallAllUsers=0",
                    f"TargetDir={RUNTIME_DIR}", "Include_pip=1", "Include_tcltk=1",
                    "Include_launcher=0", "Include_test=0", "PrependPath=0",
                    "Shortcuts=0", "AssociateFiles=0",
                ],
                cwd=str(APP_DIR),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=900,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if install.returncode not in (0, 3010):
                raise RuntimeError(
                    "Python runtime installation failed "
                    f"(exit {install.returncode}). Full setup log: {LOG_PATH}"
                )
            target_python = _resolve_runtime_python()
            if not target_python.is_file():
                fallback_py = find_existing_python()
                if fallback_py is not None:
                    say(f"Using installed Python runtime at: {fallback_py}")
                    run_checked(
                        [str(fallback_py), "-m", "venv", str(RUNTIME_DIR)],
                        "Creating isolated JARVIS Python environment",
                        300,
                    )
                    target_python = _resolve_runtime_python()
                else:
                    raise RuntimeError(
                        "Python installer completed but python.exe is missing. "
                        "Please check antivirus quarantine and try again."
                    )

    # 2. Ensure pip exists, then install required core packages first
    update_setup_status("Core Setup...")
    _ensure_pip(target_python)
    req_core = APP_DIR / "requirements.txt"
    if req_core.is_file():
        update_setup_status("Installing Core...")
        speak_setup("Voice engine aur desktop control modules install ho rahe hain.")
        run_checked(
            [
                str(target_python), "-m", "pip", "install",
                "--disable-pip-version-check", "--retries", "3", "--timeout", "45",
                "-r", str(req_core),
            ],
            "Downloading and installing core JARVIS voice, orb, and tray dependencies",
            1800,
            on_line=_on_pip_line,
        )

    # 3. Pre-warm offline TinyASR English + Hindi + LID models (~76 MB one-time) so first orb click is instant
    try:
        cache_dir = APP_DIR / "data" / "models" / "tinyasr"
        cache_dir.mkdir(parents=True, exist_ok=True)
        update_setup_status("Voice AI Models...")
        speak_setup(
            "Offline Hindi aur English voice models download kar raha hoon, bas thoda aur wait kijiye.",
            python_exe=target_python,
        )
        warm_code = (
            "from pathlib import Path; import pytinyasr; "
            f"c = Path({str(cache_dir)!r}); "
            "print('MODEL_EN', flush=True); "
            "m_en = pytinyasr.Model.from_pretrained('en', threads=2, cache_dir=c); m_en.close(); "
            "print('MODEL_HI', flush=True); "
            "m_hi = pytinyasr.Model.from_pretrained('hi', threads=2, cache_dir=c); m_hi.close(); "
            "print('MODEL_LID', flush=True); "
            "lid = pytinyasr.LanguageDetector.from_pretrained(threads=2, cache_dir=c); lid.close()"
        )
        def _on_asr_line(line: str) -> None:
            if "MODEL_EN" in line:
                update_setup_status("English Voice...")
            elif "MODEL_HI" in line:
                update_setup_status("Hindi Voice...")
            elif "MODEL_LID" in line:
                update_setup_status("Voice AI Ready")
        run_checked(
            [str(target_python), "-c", warm_code],
            "Downloading offline TinyASR voice models (English + Hindi)",
            600,
            on_line=_on_asr_line,
        )
    except Exception as asr_exc:
        say(f"TinyASR model pre-download skipped (will download on first mic use): {asr_exc}")

    # 4. Install optional AI/automation packages best-effort so one optional package never blocks launch
    req_opt = APP_DIR / "requirements-optional.txt"
    if req_opt.is_file():
        try:
            update_setup_status("Final Modules...")
            run_checked(
                [
                    str(target_python), "-m", "pip", "install",
                    "--disable-pip-version-check", "--retries", "2", "--timeout", "45",
                    "-r", str(req_opt),
                ],
                "Downloading and installing optional AI & automation dependencies",
                1800,
                on_line=_on_pip_line,
            )
        except Exception as opt_exc:
            say(f"Optional dependency warning (JARVIS will still launch cleanly): {opt_exc}")

    MARKER.write_text(
        json.dumps(
            {"python": PYTHON_VERSION, "requirements": fingerprint},
            indent=2,
        ),
        encoding="utf-8",
    )
    update_setup_status("System Ready", state="SPEAKING")
    say("Automatic setup completed successfully.")
    return target_python


def main() -> int:
    try:
        if os.name != "nt" or sys.maxsize <= 2**32:
            raise RuntimeError("This installer currently supports 64-bit Windows only.")
        if not (APP_DIR / "main.py").is_file():
            raise RuntimeError("JARVIS application files are missing. Reinstall JARVIS.")

        python = _runtime_is_ready()
        just_provisioned = False
        if python is None:
            just_provisioned = True
            start_setup_orb()
            python = provision_runtime()
            say("All declared Python dependencies are installed.")
            update_setup_status("Launching...", state="THINKING")
            stop_setup_orb()

        child_env = os.environ.copy()
        child_env["JARVIS_HOME"] = str(APP_DIR)
        if just_provisioned:
            child_env["JARVIS_JUST_PROVISIONED"] = "1"
        args = [str(python), str(APP_DIR / "main.py"), *sys.argv[1:]]
        if "--self-test" in sys.argv or "--headless" in sys.argv or "--command" in sys.argv:
            return subprocess.run(
                args, cwd=str(APP_DIR), env=child_env, check=False
            ).returncode
        pythonw = _resolve_runtime_pythonw(python)
        subprocess.Popen(
            [str(pythonw), str(APP_DIR / "main.py"), *sys.argv[1:]],
            cwd=str(APP_DIR),
            env=child_env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
        say("JARVIS is starting.")
        return 0
    except Exception as exc:
        stop_setup_orb()
        show_error(
            "JARVIS could not finish automatic setup.\n\n"
            f"{exc}\n\nCheck your internet connection and launch JARVIS again. "
            f"Setup details are saved in: {LOG_PATH}\nYour existing files and settings have not been removed."
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
