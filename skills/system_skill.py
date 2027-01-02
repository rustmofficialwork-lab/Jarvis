"""System control & telemetry skill (cross-platform with safe fallbacks)."""
from __future__ import annotations

import datetime
import ctypes
import os
import shutil
import subprocess
import sys
from typing import Dict

import core.desktop_automation as _desktop_auto
from core.desktop_automation import (
    close_application,
    dictate_text as _dictate_text,
    media_control as _media_control,
    open_application,
    set_brightness as _set_brightness,
    window_control as _window_control,
)
from core.proactive import collect_system_metrics
from core.vision import capture_screenshot

SKILL_DESCRIPTION = (
    "Time, date, battery/RAM/CPU status, open/close apps, volume, media, brightness, "
    "window control, dictation, clipboard, active window, lock PC, screenshot."
)
SKILL_ACTIONS = [
    "get_time", "get_date", "system_status", "open_app", "close_app",
    "set_volume", "media_control", "set_brightness", "window_control",
    "list_windows", "focus_window", "snap_window", "arrange_split_screen",
    "dictate_text", "clipboard_copy", "clipboard_read", "active_window",
    "lock_pc", "screenshot", "ui_inspect", "ui_click", "ui_type",
]


def get_time() -> Dict[str, object]:
    now = datetime.datetime.now().strftime("%I:%M %p")
    return {"ok": True, "output": f"Abhi time hai {now}."}


def get_date() -> Dict[str, object]:
    today = datetime.datetime.now().strftime("%A, %d %B %Y")
    return {"ok": True, "output": f"Aaj ki date hai {today}."}


def system_status() -> Dict[str, object]:
    m = collect_system_metrics()
    parts = [f"Online: {'Yes' if m.get('online') else 'No'}"]
    if m.get("disk_free_gb") is not None:
        parts.append(f"Disk Free: {m['disk_free_gb']} GB")
    if m.get("cpu_pct") is not None:
        parts.append(f"CPU: {m['cpu_pct']}%")
    if m.get("ram_pct") is not None:
        parts.append(f"RAM: {m['ram_pct']}%")
    if m.get("battery_pct") is not None:
        state = "charging" if m.get("battery_plugged") else "on battery"
        parts.append(f"Battery: {m['battery_pct']}% ({state})")
    return {"ok": True, "metrics": m, "output": " | ".join(parts)}


def open_app(app: str) -> Dict[str, object]:
    return open_application(app)


def close_app(app: str) -> Dict[str, object]:
    return close_application(app)


def media_control(action: str, steps: int = 5) -> Dict[str, object]:
    return _media_control(action, steps=steps)


def set_brightness(level: int) -> Dict[str, object]:
    return _set_brightness(level)


def window_control(action: str) -> Dict[str, object]:
    return _window_control(action)


def dictate_text(text: str) -> Dict[str, object]:
    return _dictate_text(text)


def clipboard_copy(text: str) -> Dict[str, object]:
    return _desktop_auto.set_clipboard_text(text)


def clipboard_read() -> Dict[str, object]:
    txt = _desktop_auto.get_clipboard_text()
    if not txt:
        return {"ok": False, "error": "Clipboard khali hai Boss."}
    return {"ok": True, "text": txt, "output": txt[:800]}


def active_window() -> Dict[str, object]:
    title = _desktop_auto.get_active_window_title()
    if not title:
        return {"ok": False, "error": "Active window title detect nahi hua."}
    return {"ok": True, "title": title, "output": f"Abhi active window hai: {title}"}


def set_volume(level: int) -> Dict[str, object]:
    try:
        lvl = max(0, min(100, int(level)))
    except (TypeError, ValueError):
        return {"ok": False, "error": f"Invalid volume level: {level}"}
    if os.name == "nt":
        try:
            winmm = ctypes.WinDLL("winmm", use_last_error=True)
            device = ctypes.c_uint(-1).value
            channel = round(0xFFFF * lvl / 100)
            requested = channel | (channel << 16)
            set_result = winmm.waveOutSetVolume(device, requested)
            if set_result:
                return {"ok": False, "error": f"Windows volume API failed with code {set_result}."}
            actual = ctypes.c_uint()
            get_result = winmm.waveOutGetVolume(device, ctypes.byref(actual))
            if get_result:
                return {"ok": False, "error": f"Could not verify Windows volume (API code {get_result})."}
            left, right = actual.value & 0xFFFF, actual.value >> 16
            actual_level = round(((left + right) / 2) * 100 / 0xFFFF)
            if actual_level != lvl:
                return {
                    "ok": False,
                    "error": f"Windows reported volume {actual_level}% after requesting {lvl}%.",
                }
            return {"ok": True, "output": f"Volume set to {actual_level}%."}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
    if sys.platform == "darwin" and shutil.which("osascript"):
        try:
            res = subprocess.run(
                ["osascript", "-e", f"set volume output volume {lvl}"],
                capture_output=True, text=True, timeout=5, check=False,
            )
            if res.returncode == 0:
                return {"ok": True, "output": f"Volume set to {lvl}%."}
            return {"ok": False, "error": res.stderr.strip() or f"osascript exit {res.returncode}"}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
    if sys.platform.startswith("linux"):
        for cmd in (
            ["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{lvl}%"] if shutil.which("wpctl") else None,
            ["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{lvl}%"] if shutil.which("pactl") else None,
            ["amixer", "-D", "pulse", "sset", "Master", f"{lvl}%"] if shutil.which("amixer") else None,
        ):
            if not cmd:
                continue
            try:
                res = subprocess.run(cmd, capture_output=True, text=True, timeout=5, check=False)
                if res.returncode == 0:
                    return {"ok": True, "output": f"Volume set to {lvl}%."}
            except Exception:
                continue
    return {"ok": False, "error": "System volume control is not implemented for this platform."}


def lock_pc() -> Dict[str, object]:
    if os.name == "nt":
        try:
            result = subprocess.run(
                ["rundll32.exe", "user32.dll,LockWorkStation"],
                stdin=subprocess.DEVNULL,
                check=False,
                timeout=5,
                creationflags=0x08000000,
            )
            if result.returncode != 0:
                return {"ok": False, "error": f"Windows lock command failed with exit code {result.returncode}."}
            return {"ok": True, "output": "PC locked."}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
    if sys.platform == "darwin" and shutil.which("pmset"):
        try:
            res = subprocess.run(["pmset", "displaysleepnow"], capture_output=True, timeout=5, check=False)
            if res.returncode == 0:
                return {"ok": True, "output": "Mac screen locked/slept."}
            return {"ok": False, "error": f"pmset exited with {res.returncode}."}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
    if sys.platform.startswith("linux"):
        for cmd in (
            ["loginctl", "lock-session"] if shutil.which("loginctl") else None,
            ["xdg-screensaver", "lock"] if shutil.which("xdg-screensaver") else None,
            ["gnome-screensaver-command", "-l"] if shutil.which("gnome-screensaver-command") else None,
        ):
            if not cmd:
                continue
            try:
                res = subprocess.run(cmd, capture_output=True, timeout=5, check=False)
                if res.returncode == 0:
                    return {"ok": True, "output": "Session locked."}
            except Exception:
                continue
    return {"ok": False, "error": "No supported screen-lock command found on this platform."}


def screenshot() -> Dict[str, object]:
    res = capture_screenshot()
    if res.get("ok"):
        return {**res, "output": f"Screenshot saved to {res['path']}"}
    return res


def ui_inspect(max_elements: int = 25) -> Dict[str, object]:
    from core.ui_automation import format_ui_summary, inspect_active_window_ui
    res = inspect_active_window_ui(max_elements=max_elements)
    if res.get("ok"):
        return {**res, "output": format_ui_summary(res)}
    return res


def ui_click(target: str = "", control_type: str = "") -> Dict[str, object]:
    from core.ui_automation import click_ui_element
    res = click_ui_element(target, control_type=control_type)
    if res.get("ok"):
        return {**res, "output": f"'{res.get('clicked', target)}' par click kar diya."}
    return res


def ui_type(target: str = "", text: str = "", submit: bool = False) -> Dict[str, object]:
    from core.ui_automation import type_into_ui_element
    return type_into_ui_element(target, text, submit=bool(submit))


def list_windows(limit: int = 30) -> Dict[str, object]:
    from core.window_manager import list_open_windows
    return list_open_windows(limit=limit)


def focus_window(app: str = "") -> Dict[str, object]:
    from core.window_manager import focus_window as _focus_window
    return _focus_window(app)


def snap_window(app: str = "", side: str = "left") -> Dict[str, object]:
    from core.window_manager import snap_window as _snap_window
    return _snap_window(app, side=side)


def arrange_split_screen(left_app: str = "", right_app: str = "") -> Dict[str, object]:
    from core.window_manager import arrange_split_screen as _arrange
    return _arrange(left_app, right_app)
