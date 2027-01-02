"""Hybrid OS & Browser control: native APIs first, optional GUI/Playwright fallback."""
from __future__ import annotations

import html as html_mod
import os
import re
import shutil
import subprocess
import sys
import urllib.request
import webbrowser
from typing import Dict, List

from core.safety import classify_command

SAFE_APP_ALIASES: Dict[str, List[str]] = {
    "chrome": ["chrome", "google-chrome", "chromium", "Google Chrome"],
    "google chrome": ["chrome", "google-chrome", "chromium", "Google Chrome"],
    "edge": ["msedge", "microsoft-edge", "Microsoft Edge"],
    "firefox": ["firefox", "Firefox"],
    "safari": ["Safari"],
    "vscode": ["code", "Visual Studio Code"],
    "vs code": ["code", "Visual Studio Code"],
    "notepad": ["notepad", "gedit", "kate", "TextEdit"],
    "notes": ["Notes", "notepad"],
    "calculator": ["calc", "gnome-calculator", "kcalc", "Calculator"],
    "calc": ["calc", "gnome-calculator", "Calculator"],
    "explorer": ["explorer", "nautilus", "dolphin", "thunar", "Finder"],
    "file explorer": ["explorer", "nautilus", "dolphin", "thunar", "Finder"],
    "files": ["explorer", "nautilus", "dolphin", "thunar", "Finder"],
    "finder": ["Finder"],
    "terminal": ["wt", "cmd", "gnome-terminal", "konsole", "x-terminal-emulator", "Terminal"],
    "cmd": ["cmd", "wt"],
    "powershell": ["powershell", "pwsh"],
    "paint": ["mspaint", "gimp", "pinta"],
    "task manager": ["taskmgr"],
    "word": ["winword", "libreoffice --writer"],
    "excel": ["excel", "libreoffice --calc"],
    "powerpoint": ["powerpnt", "libreoffice --impress"],
    "vlc": ["vlc"],
    "spotify": ["spotify"],
    "discord": ["discord"],
    "telegram": ["telegram"],
    "whatsapp": ["whatsapp"],
}

_WINDOWS_URI_APPS: Dict[str, str] = {
    "settings": "ms-settings:",
    "windows settings": "ms-settings:",
    "whatsapp": "whatsapp:",
    "spotify": "spotify:",
    "store": "ms-windows-store:",
    "microsoft store": "ms-windows-store:",
    "camera": "microsoft.windows.camera:",
    "clock": "ms-clock:",
    "calendar": "outlookcal:",
    "mail": "mailto:",
    "youtube": "https://www.youtube.com",
    "gmail": "https://mail.google.com",
    "github": "https://github.com",
    "chatgpt": "https://chatgpt.com",
    "google": "https://www.google.com",
}

_SAFE_CLOSE_MAP: Dict[str, str] = {
    "chrome": "chrome.exe",
    "google chrome": "chrome.exe",
    "edge": "msedge.exe",
    "firefox": "firefox.exe",
    "notepad": "notepad.exe",
    "calculator": "CalculatorApp.exe",
    "calc": "CalculatorApp.exe",
    "vscode": "Code.exe",
    "vs code": "Code.exe",
    "paint": "mspaint.exe",
    "spotify": "Spotify.exe",
    "discord": "Discord.exe",
    "telegram": "Telegram.exe",
    "whatsapp": "WhatsApp.exe",
    "vlc": "vlc.exe",
    "word": "WINWORD.EXE",
    "excel": "EXCEL.EXE",
    "powerpoint": "POWERPNT.EXE",
}

_PROTECTED_PROCESSES = {
    "explorer.exe", "csrss.exe", "lsass.exe", "winlogon.exe", "wininit.exe",
    "services.exe", "svchost.exe", "smss.exe", "system", "dwm.exe",
}

_WINDOWS_CONSOLE_APPS = {"cmd", "powershell", "pwsh"}


def _find_windows_start_shortcut(query: str) -> str:
    """Locate an installed Windows Start Menu shortcut (.lnk) matching app query."""
    if os.name != "nt":
        return ""
    q = (query or "").strip().lower()
    if not q or len(q) < 2:
        return ""
    roots = [
        os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu", "Programs"),
        os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"), "Microsoft", "Windows", "Start Menu", "Programs"),
    ]
    exact = ""
    partial = ""
    for base in roots:
        if not base or not os.path.isdir(base):
            continue
        for dirpath, _dirs, files in os.walk(base):
            for fname in files:
                if not fname.lower().endswith(".lnk"):
                    continue
                stem = fname[:-4].lower()
                full = os.path.join(dirpath, fname)
                if stem == q:
                    exact = full
                    break
                if q in stem and not partial:
                    partial = full
            if exact:
                break
        if exact:
            break
    return exact or partial


def open_application(app_name: str) -> Dict[str, object]:
    key = (app_name or "").strip().lower()
    if not key:
        return {"ok": False, "error": "Empty app name"}
    if key.startswith(("http://", "https://", "www.")):
        url = key if key.startswith("http") else f"https://{key}"
        if not webbrowser.open(url):
            return {"ok": False, "error": f"No browser accepted the URL: {url}"}
        return {"ok": True, "output": f"Opened URL: {url}", "app": url}

    # Direct web / Windows URI shortcuts (Settings, YouTube, Gmail, WhatsApp, Spotify, etc.)
    if key in _WINDOWS_URI_APPS:
        uri = _WINDOWS_URI_APPS[key]
        if uri.startswith("https://"):
            if webbrowser.open(uri):
                return {"ok": True, "output": f"Opened {app_name}", "app": key}
        elif os.name == "nt":
            try:
                os.startfile(uri)  # type: ignore[attr-defined]
                return {"ok": True, "output": f"Launched {app_name}", "app": key}
            except OSError:
                pass

    candidates = SAFE_APP_ALIASES.get(key, [key])
    for cand in candidates:
        parts = cand.split()
        exe = shutil.which(parts[0])
        if exe or (os.name == "nt" and parts[0] in {"calc", "notepad", "mspaint", "explorer", "cmd", "wt", "msedge", "taskmgr"}):
            try:
                if os.name == "nt":
                    # Do NOT pass CREATE_NO_WINDOW (0x08000000), otherwise cmd/terminal launches hidden.
                    flags = 0x00000010 if parts[0].lower() in _WINDOWS_CONSOLE_APPS else 0
                    subprocess.Popen(parts, shell=False, creationflags=flags)
                else:
                    subprocess.Popen(parts, shell=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return {"ok": True, "output": f"Launched {app_name}", "app": key}
            except Exception as exc:
                return {"ok": False, "error": f"Failed to launch {app_name}: {exc}"}

    # Windows Start Menu shortcut discovery for ANY installed app
    shortcut = _find_windows_start_shortcut(key)
    if shortcut and os.name == "nt":
        try:
            os.startfile(shortcut)  # type: ignore[attr-defined]
            return {"ok": True, "output": f"Launched {app_name}", "app": key}
        except Exception as exc:
            return {"ok": False, "error": f"Failed to launch {app_name}: {exc}"}

    if sys.platform == "darwin" and shutil.which("open"):
        for cand in candidates:
            try:
                res = subprocess.run(["open", "-a", cand], capture_output=True, text=True, timeout=8, check=False)
                if res.returncode == 0:
                    return {"ok": True, "output": f"Launched {app_name}", "app": key}
            except Exception:
                continue
    return {"ok": False, "error": f"Application '{app_name}' not found on this system."}


def close_application(app_name: str) -> Dict[str, object]:
    """Gracefully close a non-critical user application by friendly name."""
    key = (app_name or "").strip().lower()
    if not key:
        return {"ok": False, "error": "Empty app name."}
    target = _SAFE_CLOSE_MAP.get(key)
    if not target:
        safe_token = re.sub(r"[^a-z0-9_.-]", "", key)
        if not safe_token:
            return {"ok": False, "error": f"Invalid app name: {app_name}"}
        target = safe_token if safe_token.endswith(".exe") else (f"{safe_token}.exe" if os.name == "nt" else safe_token)
    if target.lower() in _PROTECTED_PROCESSES:
        return {"ok": False, "error": f"Safety block: cannot close protected system process '{target}'."}
    try:
        if os.name == "nt":
            res = subprocess.run(
                ["taskkill", "/IM", target, "/T"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
                creationflags=0x08000000,
            )
            if res.returncode == 0:
                return {"ok": True, "output": f"Closed {app_name}.", "app": key}
            return {"ok": False, "error": f"{app_name} band nahi ho paaya (maybe already closed)."}
        if shutil.which("pkill"):
            proc_name = target.removesuffix(".exe")
            res = subprocess.run(["pkill", "-f", proc_name], capture_output=True, text=True, timeout=6, check=False)
            if res.returncode == 0:
                return {"ok": True, "output": f"Closed {app_name}.", "app": key}
        return {"ok": False, "error": f"Could not close {app_name}."}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def get_active_window_title() -> str:
    """Return the title of the currently focused desktop window (zero extra dependencies)."""
    if os.name == "nt":
        try:
            import ctypes
            user32 = ctypes.windll.user32
            hwnd = user32.GetForegroundWindow()
            if not hwnd:
                return ""
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return ""
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            return buf.value.strip()[:160]
        except Exception:
            return ""
    if sys.platform.startswith("linux") and shutil.which("xdotool"):
        try:
            res = subprocess.run(["xdotool", "getactivewindow", "getwindowname"], capture_output=True, text=True, timeout=2, check=False)
            if res.returncode == 0:
                return res.stdout.strip()[:160]
        except Exception:
            pass
    return ""


def get_clipboard_text(max_chars: int = 4000) -> str:
    """Read plain text from the OS clipboard safely."""
    try:
        if os.name == "nt":
            res = subprocess.run(
                ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", "Get-Clipboard -Raw"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=4,
                check=False,
                creationflags=0x08000000,
            )
            if res.returncode == 0:
                return (res.stdout or "").strip()[:max_chars]
        elif sys.platform == "darwin" and shutil.which("pbpaste"):
            res = subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=3, check=False)
            if res.returncode == 0:
                return (res.stdout or "").strip()[:max_chars]
        elif shutil.which("xclip"):
            res = subprocess.run(["xclip", "-selection", "clipboard", "-o"], capture_output=True, text=True, timeout=3, check=False)
            if res.returncode == 0:
                return (res.stdout or "").strip()[:max_chars]
        elif shutil.which("xsel"):
            res = subprocess.run(["xsel", "--clipboard", "--output"], capture_output=True, text=True, timeout=3, check=False)
            if res.returncode == 0:
                return (res.stdout or "").strip()[:max_chars]
    except Exception:
        pass
    return ""


def set_clipboard_text(text: str) -> Dict[str, object]:
    """Copy plain text to the OS clipboard safely."""
    payload = str(text or "")
    if not payload:
        return {"ok": False, "error": "Nothing to copy."}
    try:
        if os.name == "nt":
            res = subprocess.run(
                ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command",
                 "$input | Out-String | Set-Clipboard"],
                input=payload,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=4,
                check=False,
                creationflags=0x08000000,
            )
            if res.returncode == 0:
                return {"ok": True, "output": "Clipboard par copy kar diya Boss."}
        elif sys.platform == "darwin" and shutil.which("pbcopy"):
            res = subprocess.run(["pbcopy"], input=payload, text=True, timeout=3, check=False)
            if res.returncode == 0:
                return {"ok": True, "output": "Clipboard par copy kar diya Boss."}
        elif shutil.which("xclip"):
            res = subprocess.run(["xclip", "-selection", "clipboard"], input=payload, text=True, timeout=3, check=False)
            if res.returncode == 0:
                return {"ok": True, "output": "Clipboard par copy kar diya Boss."}
        elif shutil.which("xsel"):
            res = subprocess.run(["xsel", "--clipboard", "--input"], input=payload, text=True, timeout=3, check=False)
            if res.returncode == 0:
                return {"ok": True, "output": "Clipboard par copy kar diya Boss."}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": False, "error": "Clipboard tool unavailable on this platform."}


def _win_press_vk(vk_code: int, repeat: int = 1) -> bool:
    if os.name != "nt":
        return False
    try:
        import ctypes
        user32 = ctypes.windll.user32
        KEYEVENTF_KEYUP = 0x0002
        for _ in range(max(1, int(repeat))):
            user32.keybd_event(vk_code, 0, 0, 0)
            user32.keybd_event(vk_code, 0, KEYEVENTF_KEYUP, 0)
        return True
    except Exception:
        return False


def media_control(action: str, steps: int = 5) -> Dict[str, object]:
    """Send native OS media keys (play_pause, next, previous, stop, volume_up, volume_down, mute)."""
    act = (action or "").strip().lower()
    vk_map = {
        "play_pause": (0xB3, "Media play/pause toggle kar diya Boss.", 1),
        "pause": (0xB3, "Media pause kar diya Boss.", 1),
        "play": (0xB3, "Media play kar diya Boss.", 1),
        "next": (0xB0, "Next track par switch kar diya Boss.", 1),
        "previous": (0xB1, "Previous track chala diya Boss.", 1),
        "stop": (0xB2, "Media stop kar diya Boss.", 1),
        "mute": (0xAD, "Audio mute toggle kar diya Boss.", 1),
        "volume_up": (0xAF, "Volume badha diya Boss.", max(1, min(15, int(steps)))),
        "volume_down": (0xAE, "Volume kam kar diya Boss.", max(1, min(15, int(steps)))),
    }
    entry = vk_map.get(act)
    if not entry:
        return {"ok": False, "error": f"Unknown media action: {action}"}
    vk, msg, count = entry
    if os.name == "nt":
        if _win_press_vk(vk, repeat=count):
            return {"ok": True, "output": msg}
        return {"ok": False, "error": "Windows media key call failed."}
    if sys.platform.startswith("linux") and shutil.which("playerctl") and act in {"play_pause", "pause", "play", "next", "previous", "stop"}:
        p_act = "play-pause" if act == "play_pause" else act
        res = subprocess.run(["playerctl", p_act], capture_output=True, timeout=4, check=False)
        if res.returncode == 0:
            return {"ok": True, "output": msg}
    return {"ok": False, "error": f"Media control '{act}' is not supported on this platform."}


def set_brightness(level: int) -> Dict[str, object]:
    """Adjust laptop screen brightness (0-100%) using native Windows WMI or Linux xbacklight/brightnessctl."""
    try:
        lvl = max(5, min(100, int(level)))
    except (TypeError, ValueError):
        return {"ok": False, "error": f"Invalid brightness level: {level}"}
    if os.name == "nt":
        ps = f"(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods).WmiSetBrightness(1,{lvl})"
        try:
            res = subprocess.run(
                ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=6,
                check=False,
                creationflags=0x08000000,
            )
            if res.returncode == 0:
                return {"ok": True, "output": f"Brightness {lvl}% set kar di Boss."}
            return {"ok": False, "error": "Brightness change supported nahi hai (external monitor ya desktop display)."}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
    if shutil.which("brightnessctl"):
        res = subprocess.run(["brightnessctl", "set", f"{lvl}%"], capture_output=True, timeout=4, check=False)
        if res.returncode == 0:
            return {"ok": True, "output": f"Brightness {lvl}% set kar di Boss."}
    return {"ok": False, "error": "Brightness control is not supported on this platform."}


def window_control(action: str) -> Dict[str, object]:
    """Control the active desktop window (minimize, maximize, switch, show_desktop)."""
    act = (action or "").strip().lower()
    if os.name != "nt":
        return {"ok": False, "error": "Window control is currently supported on Windows."}
    try:
        import ctypes
        user32 = ctypes.windll.user32
        KEYEVENTF_KEYUP = 0x0002
        if act in {"minimize", "maximize", "restore"}:
            hwnd = user32.GetForegroundWindow()
            if not hwnd:
                return {"ok": False, "error": "No active window found."}
            cmd = 6 if act == "minimize" else (3 if act == "maximize" else 9)
            user32.ShowWindow(hwnd, cmd)
            return {"ok": True, "output": f"Window {act} kar di Boss."}
        if act == "switch":
            # Alt+Tab
            user32.keybd_event(0x12, 0, 0, 0)
            user32.keybd_event(0x09, 0, 0, 0)
            user32.keybd_event(0x09, 0, KEYEVENTF_KEYUP, 0)
            user32.keybd_event(0x12, 0, KEYEVENTF_KEYUP, 0)
            return {"ok": True, "output": "Window switch kar di Boss."}
        if act == "show_desktop":
            # Win+D
            user32.keybd_event(0x5B, 0, 0, 0)
            user32.keybd_event(0x44, 0, 0, 0)
            user32.keybd_event(0x44, 0, KEYEVENTF_KEYUP, 0)
            user32.keybd_event(0x5B, 0, KEYEVENTF_KEYUP, 0)
            return {"ok": True, "output": "Desktop dikha diya Boss."}
        return {"ok": False, "error": f"Unknown window action: {action}"}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def dictate_text(text: str) -> Dict[str, object]:
    """Type Unicode/Hindi/English text into the currently focused input box via clipboard paste (Ctrl+V)."""
    clean = str(text or "")
    if not clean:
        return {"ok": False, "error": "Empty text to type."}
    if os.name == "nt":
        prev = get_clipboard_text()
        copied = set_clipboard_text(clean)
        if copied.get("ok"):
            try:
                import ctypes
                import time as _time
                user32 = ctypes.windll.user32
                KEYEVENTF_KEYUP = 0x0002
                user32.keybd_event(0x11, 0, 0, 0)  # Ctrl down
                user32.keybd_event(0x56, 0, 0, 0)  # V down
                user32.keybd_event(0x56, 0, KEYEVENTF_KEYUP, 0)
                user32.keybd_event(0x11, 0, KEYEVENTF_KEYUP, 0)
                _time.sleep(0.12)
                if prev:
                    set_clipboard_text(prev)
                return {"ok": True, "output": f"Type kar diya Boss: {clean[:80]}"}
            except Exception as exc:
                return {"ok": False, "error": f"Dictation paste failed: {exc}"}
    return gui_type(clean)


def type_text(text: str) -> Dict[str, object]:
    """Alias for cross-platform Unicode text typing used by UI Automation and AgentLoop."""
    return dictate_text(text)


_WIN_VK_MAP: Dict[str, int] = {
    "ctrl": 0x11, "control": 0x11, "alt": 0x12, "shift": 0x10,
    "win": 0x5B, "super": 0x5B, "meta": 0x5B,
    "enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B,
    "space": 0x20, "backspace": 0x08, "delete": 0x2E, "del": 0x2E,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74, "f6": 0x75,
    "f7": 0x76, "f8": 0x77, "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
}


def press_hotkey(keys: str) -> Dict[str, object]:
    """Press a keyboard shortcut (e.g. 'ctrl+s', 'enter', 'alt+f4') natively on Windows without pyautogui."""
    parts = [p.strip().lower() for p in re.split(r"[+\s]+", str(keys or "")) if p.strip()]
    if not parts:
        return {"ok": False, "error": "No hotkey provided."}
    if os.name == "nt":
        vks: List[int] = []
        for p in parts:
            if p in _WIN_VK_MAP:
                vks.append(_WIN_VK_MAP[p])
            elif len(p) == 1 and ("a" <= p <= "z" or "0" <= p <= "9"):
                vks.append(ord(p.upper()))
            else:
                return {"ok": False, "error": f"Unsupported key in hotkey: {p}"}
        try:
            import ctypes
            user32 = ctypes.windll.user32
            KEYEVENTF_KEYUP = 0x0002
            for vk in vks:
                user32.keybd_event(vk, 0, 0, 0)
            for vk in reversed(vks):
                user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
            return {"ok": True, "output": f"Shortcut {'+'.join(parts)} press kar diya Boss."}
        except Exception as exc:
            return {"ok": False, "error": f"Windows hotkey failed: {exc}"}
    return gui_hotkey(*parts)


def run_safe_cli(args: List[str], timeout: int = 20) -> Dict[str, object]:
    joined = " ".join(args)
    verdict = classify_command(joined)
    if not verdict.allowed:
        return {"ok": False, "blocked": True, "error": "; ".join(verdict.reasons)}
    if verdict.risk == "confirm":
        return {"ok": False, "needs_confirmation": True, "error": "; ".join(verdict.reasons)}
    try:
        kwargs: Dict[str, object] = {
            "stdin": subprocess.DEVNULL,
            "capture_output": True,
            "text": True,
            "timeout": timeout,
            "check": False,
        }
        if os.name == "nt":
            kwargs["creationflags"] = 0x08000000
        res = subprocess.run(args, **kwargs)
        return {
            "ok": res.returncode == 0,
            "returncode": res.returncode,
            "stdout": res.stdout.strip()[:4000],
            "stderr": res.stderr.strip()[:2000],
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def gui_click(x: int, y: int) -> Dict[str, object]:
    try:
        import pyautogui  # type: ignore
        pyautogui.click(x, y)
        return {"ok": True, "output": f"Clicked ({x}, {y})"}
    except Exception as exc:
        return {"ok": False, "error": f"GUI automation unavailable (install pyautogui): {exc}"}


def gui_type(text: str) -> Dict[str, object]:
    try:
        import pyautogui  # type: ignore
        pyautogui.write(text, interval=0.02)
        return {"ok": True, "output": f"Typed {len(text)} chars"}
    except Exception as exc:
        return {"ok": False, "error": f"GUI typing unavailable (install pyautogui): {exc}"}




def gui_hotkey(*keys: str) -> Dict[str, object]:
    """Trigger a keyboard shortcut safely via pyautogui."""
    clean_keys = [str(k).strip().lower() for k in keys if str(k).strip()]
    if not clean_keys:
        return {"ok": False, "error": "No keys provided"}
    try:
        import pyautogui  # type: ignore
        pyautogui.hotkey(*clean_keys)
        return {"ok": True, "output": f"Pressed hotkey: {'+'.join(clean_keys)}"}
    except Exception as exc:
        return {"ok": False, "error": f"GUI hotkey unavailable (install pyautogui): {exc}"}


def gui_scroll(clicks: int) -> Dict[str, object]:
    """Scroll the active window vertically via pyautogui."""
    try:
        import pyautogui  # type: ignore
        pyautogui.scroll(int(clicks))
        return {"ok": True, "output": f"Scrolled {int(clicks)}"}
    except Exception as exc:
        return {"ok": False, "error": f"GUI scroll unavailable (install pyautogui): {exc}"}


def _ensure_playwright_chromium() -> tuple[bool, str]:
    """Install the Playwright Chromium runtime on first browser use, not at app install."""
    try:
        from playwright.sync_api import sync_playwright  # type: ignore
        with sync_playwright() as p:
            executable = p.chromium.executable_path
        if os.path.isfile(executable):
            return True, ""
        result = subprocess.run(
            [sys.executable, "-m", "playwright", "install", "chromium"],
            capture_output=True,
            text=True,
            timeout=900,
            check=False,
        )
        if result.returncode == 0 and os.path.isfile(executable):
            return True, ""
        return False, (result.stderr or result.stdout or "Chromium download failed")[-1800:]
    except Exception as exc:
        return False, str(exc)


def browser_extract_text(url: str, timeout_ms: int = 15000, allow_install: bool = False) -> Dict[str, object]:
    if not url.startswith(("http://", "https://")):
        return {"ok": False, "error": "Only http/https URLs allowed."}
    try:
        from playwright.sync_api import sync_playwright  # type: ignore
        with sync_playwright() as p:
            executable = p.chromium.executable_path
            if not os.path.isfile(executable):
                if not allow_install:
                    raise RuntimeError("Chromium not installed (using lightweight HTTP fallback).")
                ok, detail = _ensure_playwright_chromium()
                if not ok:
                    raise RuntimeError(f"Automatic Chromium setup failed: {detail}")
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(url, timeout=timeout_ms)
            text = page.inner_text("body")
            title = page.title()
            browser.close()
        return {"ok": True, "title": title, "text": text[:5000], "engine": "playwright"}
    except Exception:
        try:
            from core.http_client import request_text
            raw_html = request_text(url, timeout=12.0)
            m = re.search(r"<title[^>]*>(.*?)</title>", raw_html, flags=re.IGNORECASE | re.DOTALL)
            title = html_mod.unescape(m.group(1).strip()) if m else url
            stripped = re.sub(r"<(script|style).*?>.*?</\1>", " ", raw_html, flags=re.IGNORECASE | re.DOTALL)
            stripped = re.sub(r"<[^>]+>", " ", stripped)
            clean = html_mod.unescape(re.sub(r"\s+", " ", stripped).strip())
            return {"ok": True, "title": title, "text": clean[:5000], "engine": "urllib"}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
