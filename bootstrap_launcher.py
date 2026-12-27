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
import urllib.request
from pathlib import Path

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
RUNTIME_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "JARVIS" / "runtime"
MARKER = RUNTIME_DIR / ".jarvis-dependencies.json"


def say(message: str) -> None:
    line = f"[JARVIS SETUP] {message}"
    print(line, flush=True)
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a", encoding="utf-8") as log:
            log.write(line + "\n")
    except OSError:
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
            SETUP_HUD.set_state("THINKING")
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


def announce_ready() -> None:
    """Use Windows' built-in speech engine; no prerecorded voice files are used."""
    if os.name != "nt" or "--self-test" in sys.argv or "--headless" in sys.argv:
        return
    script = (
        "$s=New-Object -ComObject SAPI.SpVoice; "
        "$s.Speak('System ready. JARVIS is online.') | Out-Null"
    )
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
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


def download(url: str, destination: Path) -> None:
    request = urllib.request.Request(
        url, headers={"User-Agent": "JARVIS-FirstRun-Setup/4"}
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        total = int(response.headers.get("Content-Length", "0") or 0)
        done = 0
        with destination.open("wb") as output:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                output.write(chunk)
                done += len(chunk)
                if total:
                    percent = min(100, int(done * 100 / total))
                    print(f"\r[JARVIS SETUP] Downloading Python: {percent}%", end="", flush=True)
    if total:
        print(flush=True)


def run_checked(
    command: list[str],
    label: str,
    timeout: int = 1800,
    env: dict[str, str] | None = None,
) -> None:
    say(label)
    say("Command: " + subprocess.list2cmdline(command))
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    tail = deque(maxlen=120)
    with LOG_PATH.open("a", encoding="utf-8") as log:
        log.write(f"\n--- {label} ---\n")
        process = subprocess.Popen(
            command,
            cwd=str(APP_DIR),
            env=env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            bufsize=1,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        assert process.stdout is not None
        for line in process.stdout:
            print(line, end="", flush=True)
            log.write(line)
            log.flush()
            tail.append(line)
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


def provision_runtime() -> Path:
    python = RUNTIME_DIR / "python.exe"
    fingerprint = requirements_fingerprint()
    if python.exists() and MARKER.exists():
        try:
            marker = json.loads(MARKER.read_text(encoding="utf-8"))
            if (
                marker.get("python") == PYTHON_VERSION
                and marker.get("requirements") == fingerprint
            ):
                run_checked([str(python), "-m", "pip", "--version"], "Checking installed packages", 60)
                say("Dependencies are already up to date.")
                return python
        except Exception:
            say("Existing runtime needs repair; checking it again.")

    RUNTIME_DIR.parent.mkdir(parents=True, exist_ok=True)
    staging = RUNTIME_DIR.with_name("runtime-setup")
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True, exist_ok=True)
    temp_dir = Path(tempfile.mkdtemp(prefix="jarvis-setup-"))
    try:
        installer = temp_dir / "python-installer.exe"
        say(f"Downloading private Python {PYTHON_VERSION} (includes pip and Tk support)...")
        download(PYTHON_INSTALLER_URL, installer)
        install = subprocess.run(
            [
                str(installer), "/quiet", "InstallAllUsers=0",
                f"TargetDir={staging}", "Include_pip=1", "Include_tcltk=1",
                "Include_launcher=0", "Include_test=0", "PrependPath=0",
                "Shortcuts=0", "AssociateFiles=0",
            ],
            cwd=str(APP_DIR),
            stdout=None,
            stderr=None,
            text=True,
            timeout=900,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if install.returncode not in (0, 3010):
            raise RuntimeError(
                "Python runtime installation failed "
                f"(exit {install.returncode}). Full setup log: {LOG_PATH}"
            )
        staging_python = staging / "python.exe"
        if not staging_python.is_file():
            raise RuntimeError("Python installer completed but python.exe is missing.")

        run_checked(
            [
                str(staging_python), "-m", "pip", "install",
                "--disable-pip-version-check", "--retries", "3", "--timeout", "30",
                "-r", str(APP_DIR / "requirements.txt"),
                "-r", str(APP_DIR / "requirements-optional.txt"),
            ],
            "Downloading and installing JARVIS AI, voice, vision and automation dependencies",
            2400,
        )
        (staging / ".jarvis-dependencies.json").write_text(
            json.dumps(
                {"python": PYTHON_VERSION, "requirements": fingerprint},
                indent=2,
            ),
            encoding="utf-8",
        )
        if RUNTIME_DIR.exists():
            shutil.rmtree(RUNTIME_DIR, ignore_errors=True)
        staging.replace(RUNTIME_DIR)
        say("Automatic setup completed successfully.")
        return RUNTIME_DIR / "python.exe"
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


def main() -> int:
    try:
        if os.name != "nt" or sys.maxsize <= 2**32:
            raise RuntimeError("This installer currently supports 64-bit Windows only.")
        if not (APP_DIR / "main.py").is_file():
            raise RuntimeError("JARVIS application files are missing. Reinstall JARVIS.")
        start_setup_orb()
        python = provision_runtime()
        say("All declared Python dependencies are installed.")
        announce_ready()
        stop_setup_orb()
        child_env = os.environ.copy()
        child_env["JARVIS_HOME"] = str(APP_DIR)
        args = [str(python), str(APP_DIR / "main.py"), *sys.argv[1:]]
        if "--self-test" in sys.argv or "--headless" in sys.argv or "--command" in sys.argv:
            return subprocess.run(
                args, cwd=str(APP_DIR), env=child_env, check=False
            ).returncode
        pythonw = RUNTIME_DIR / "pythonw.exe"
        if not pythonw.exists():
            pythonw = python
        subprocess.Popen(
            [str(pythonw), str(APP_DIR / "main.py"), *sys.argv[1:]],
            cwd=str(APP_DIR),
            env=child_env,
            close_fds=True,
            creationflags=getattr(subprocess, "DETACHED_PROCESS", 0)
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
