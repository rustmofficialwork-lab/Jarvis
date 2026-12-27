"""Cross-platform OS, hardware, audio device, and resource detection for JARVIS."""
from __future__ import annotations

import os
import platform
import shutil
import socket
import sys
import urllib.request
from pathlib import Path
from typing import Dict, List


def detect_os() -> Dict[str, str]:
    """Identify the operating system in a normalized cross-platform format."""
    sys_name = platform.system().lower()
    if sys_name == "windows":
        os_key = "windows"
    elif sys_name == "darwin":
        os_key = "macos"
    else:
        os_key = "linux"
    return {
        "os": os_key,
        "system": platform.system(),
        "release": platform.release(),
        "version": platform.version(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "python_executable": sys.executable,
    }


def detect_resources(base_dir: Path | None = None) -> Dict[str, object]:
    """Inspect CPU, RAM, and free disk space using psutil when available, else stdlib."""
    info: Dict[str, object] = {
        "cpu_count": os.cpu_count() or 1,
        "ram_total_gb": None,
        "ram_available_gb": None,
        "disk_free_gb": None,
        "psutil_available": False,
    }
    target = str(base_dir or Path.cwd())
    try:
        usage = shutil.disk_usage(target)
        info["disk_free_gb"] = round(usage.free / (1024 ** 3), 2)
    except OSError:
        pass
    try:
        import psutil  # type: ignore

        info["psutil_available"] = True
        vm = psutil.virtual_memory()
        info["ram_total_gb"] = round(vm.total / (1024 ** 3), 2)
        info["ram_available_gb"] = round(vm.available / (1024 ** 3), 2)
    except Exception:
        # Lightweight POSIX fallback for RAM detection
        if hasattr(os, "sysconf") and "SC_PAGE_SIZE" in os.sysconf_names and "SC_PHYS_PAGES" in os.sysconf_names:
            try:
                page = os.sysconf("SC_PAGE_SIZE")
                pages = os.sysconf("SC_PHYS_PAGES")
                info["ram_total_gb"] = round((page * pages) / (1024 ** 3), 2)
            except (ValueError, OSError):
                pass
    return info


def detect_audio_devices() -> Dict[str, object]:
    """List available microphone and speaker devices without opening an audio stream."""
    inputs: List[Dict[str, object]] = []
    outputs: List[Dict[str, object]] = []
    default_input = None
    default_output = None
    backend = "none"
    note = ""

    try:
        import sounddevice as sd  # type: ignore

        backend = "sounddevice"
        devices = sd.query_devices()
        try:
            defaults = sd.default.device
            if isinstance(defaults, (list, tuple)) and len(defaults) == 2:
                default_input, default_output = defaults[0], defaults[1]
        except Exception:
            pass
        for idx, dev in enumerate(devices):
            entry = {
                "index": idx,
                "name": str(dev.get("name", f"Device {idx}")),
                "max_input_channels": int(dev.get("max_input_channels", 0)),
                "max_output_channels": int(dev.get("max_output_channels", 0)),
                "default_samplerate": dev.get("default_samplerate"),
            }
            if entry["max_input_channels"] > 0:
                inputs.append(entry)
            if entry["max_output_channels"] > 0:
                outputs.append(entry)
    except ImportError:
        note = "Install sounddevice to enumerate microphones and speakers."
    except Exception as exc:
        note = f"Audio enumeration unavailable: {exc}"

    return {
        "backend": backend,
        "input_count": len(inputs),
        "output_count": len(outputs),
        "default_input": default_input,
        "default_output": default_output,
        "inputs": inputs[:12],
        "outputs": outputs[:12],
        "note": note,
    }


def detect_gui_capabilities() -> Dict[str, object]:
    """Check whether Tkinter GUI and display server are available."""
    tk_ok = False
    try:
        import tkinter  # noqa: F401

        tk_ok = True
    except Exception:
        tk_ok = False

    os_key = detect_os()["os"]
    has_display = True
    if os_key == "linux":
        has_display = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    return {
        "tkinter_available": tk_ok,
        "display_available": has_display,
        "gui_ready": bool(tk_ok and has_display),
    }


def check_ollama_status(base_url: str = "http://127.0.0.1:11434/v1", timeout: float = 1.5) -> Dict[str, object]:
    """Check if local Ollama server is reachable and whether qwen2.5:1.5b is installed."""
    binary = shutil.which("ollama")
    root = base_url.rstrip("/")
    if root.endswith("/v1"):
        root = root[:-3]
    status: Dict[str, object] = {
        "binary_found": bool(binary),
        "binary_path": binary or "",
        "server_reachable": False,
        "pinned_model": "qwen2.5:1.5b",
        "pinned_model_installed": False,
        "models": [],
    }
    try:
        req = urllib.request.Request(f"{root}/api/tags", method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if 200 <= resp.status < 300:
                import json

                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
                models = [str(m.get("name", "")) for m in (data.get("models") or []) if isinstance(m, dict)]
                status["server_reachable"] = True
                status["models"] = models[:20]
                status["pinned_model_installed"] = any(
                    m == "qwen2.5:1.5b" or m.startswith("qwen2.5:1.5b") for m in models
                )
    except Exception:
        pass
    return status


def check_internet_connectivity(timeout: float = 1.5) -> bool:
    """Fast TCP check to verify basic outbound connectivity."""
    try:
        with socket.create_connection(("1.1.1.1", 53), timeout=timeout):
            return True
    except OSError:
        return False


def recommend_profile(resources: Dict[str, object]) -> str:
    """Suggest a lightweight vs balanced vs performance profile based on RAM/CPU."""
    ram = resources.get("ram_total_gb")
    cpu = int(resources.get("cpu_count") or 1)
    if isinstance(ram, (int, float)):
        if ram < 6:
            return "lite"
        if ram >= 16 and cpu >= 6:
            return "performance"
    return "balanced"


def collect_platform_report(base_dir: Path | None = None, check_network: bool = False) -> Dict[str, object]:
    """Assemble a complete cross-platform diagnostic report."""
    os_info = detect_os()
    resources = detect_resources(base_dir)
    audio = detect_audio_devices()
    gui = detect_gui_capabilities()
    ollama = check_ollama_status()
    report: Dict[str, object] = {
        "os": os_info,
        "resources": resources,
        "audio": audio,
        "gui": gui,
        "ollama": ollama,
        "recommended_profile": recommend_profile(resources),
    }
    if check_network:
        report["online"] = check_internet_connectivity()
    return report
