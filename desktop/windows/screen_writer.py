"""Safe, explicit text insertion into the currently focused Windows text field."""
from __future__ import annotations

import ctypes
import re
from dataclasses import dataclass
from ctypes import wintypes


MAX_WRITE_CHARS = 1200
_ALLOWED_CONTROL_TYPES = {"edit"}


@dataclass(frozen=True)
class FocusedTextTarget:
    control: object
    foreground_hwnd: int


def parse_screen_write_command(prompt: str) -> str | None:
    """Return text only for explicit write/type commands; never infer arbitrary text."""
    value = str(prompt or "").strip()
    value = re.sub(r"^jarvis[\s,:-]+", "", value, flags=re.IGNORECASE).strip()
    patterns = (
        r"^(?:type|enter)\s+(?:this\s*[:,-]\s*)?(.+)$",
        r"^write\s+this\s*[:,-]\s*(.+)$",
        r"^(?:likho|likh do|ye likho|yeh likho|isko likho)\s*[:,-]?\s*(.+)$",
        r"^(?:text type karo|isko type karo|ye type karo)\s*[:,-]?\s*(.+)$",
    )
    for pattern in patterns:
        match = re.match(pattern, value, flags=re.IGNORECASE | re.DOTALL)
        if match:
            text = " ".join(match.group(1).split()).strip()
            if text and len(text) <= MAX_WRITE_CHARS:
                return text
            return None
    return None


def _is_safe_edit_control(control) -> bool:
    """Allow only enabled, writable, non-password text controls."""
    try:
        control_type = str(getattr(control, "ControlTypeName", "") or "").casefold()
        if not any(kind in control_type for kind in _ALLOWED_CONTROL_TYPES):
            return False
        if bool(getattr(control, "IsPassword")):
            return False
        if not bool(getattr(control, "IsEnabled")):
            return False
        get_value_pattern = getattr(control, "GetValuePattern", None)
        pattern = get_value_pattern() if callable(get_value_pattern) else None
        if pattern is None or bool(getattr(pattern, "IsReadOnly", True)):
            return False
        if not bool(getattr(control, "IsKeyboardFocusable")):
            return False
        if not callable(getattr(control, "SetFocus", None)):
            return False
    except Exception:
        return False
    return True


def get_focused_text_target(uia_module=None) -> FocusedTextTarget:
    """Capture a safe focused text target, refusing JARVIS's own input window."""
    if __import__("os").name != "nt":
        raise RuntimeError("Screen writing is available only on Windows.")
    if uia_module is None:
        try:
            import uiautomation as uia_module
        except ImportError as exc:
            raise RuntimeError("Windows UI Automation is required for safe screen writing.") from exc
    try:
        control = uia_module.GetFocusedControl()
        user32 = ctypes.windll.user32
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        hwnd = int(user32.GetForegroundWindow() or 0)
        if not hwnd:
            raise RuntimeError("No foreground application window is active.")
        process_id = wintypes.DWORD()
        if not user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id)) or not process_id.value:
            raise RuntimeError("Windows could not identify the foreground application's process.")
        if int(process_id.value) == __import__("os").getpid():
            raise RuntimeError("Focus a text field in another application before asking JARVIS to type.")
        if not _is_safe_edit_control(control):
            raise RuntimeError(
                "The focused control is not a writable text field, or it is disabled, read-only, or a password field."
            )
        return FocusedTextTarget(control=control, foreground_hwnd=hwnd)
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(f"Could not safely identify the focused text field: {exc}") from exc


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT)]


class _INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUT_UNION)]


def type_text_into_target(target: FocusedTextTarget, text: str) -> int:
    """Insert Unicode text only; no Enter, Tab, shortcuts, or clipboard operations."""
    value = " ".join(str(text or "").split()).strip()
    if not value or len(value) > MAX_WRITE_CHARS:
        raise ValueError(f"Text must contain between 1 and {MAX_WRITE_CHARS} characters.")
    if not isinstance(target, FocusedTextTarget):
        raise TypeError("A previously validated focused text target is required.")
    control = target.control
    if not _is_safe_edit_control(control):
        raise RuntimeError("The target is no longer a safe writable text field.")
    try:
        user32 = ctypes.windll.user32
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL
        if not user32.SetForegroundWindow(target.foreground_hwnd):
            raise RuntimeError("Windows did not restore the target application to the foreground.")
        if control.SetFocus() is False:
            raise RuntimeError("Windows did not restore focus to the selected text field.")
        if int(user32.GetForegroundWindow() or 0) != target.foreground_hwnd:
            raise RuntimeError("The target application lost foreground focus; no text was entered.")
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(f"Could not focus the selected text field: {exc}") from exc

    keyup = 0x0002
    unicode_flag = 0x0004
    inputs = []
    encoded = value.encode("utf-16-le")
    for offset in range(0, len(encoded), 2):
        code_unit = int.from_bytes(encoded[offset:offset + 2], "little")
        down = _INPUT(type=1, ki=_KEYBDINPUT(0, code_unit, unicode_flag, 0, 0))
        up = _INPUT(type=1, ki=_KEYBDINPUT(0, code_unit, unicode_flag | keyup, 0, 0))
        inputs.extend((down, up))
    array_type = _INPUT * len(inputs)
    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT
    sent = user32.SendInput(len(inputs), array_type(*inputs), ctypes.sizeof(_INPUT))
    if sent != len(inputs):
        raise RuntimeError(
            "Windows accepted only part of the text input. The target app may require a different permission level."
        )
    return len(value)
