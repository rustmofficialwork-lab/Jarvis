"""Zero-dependency Pro Window Manager for Windows (Win32 ctypes).

Supports listing open windows, focusing a specific app window by title,
snapping left/right/maximize cleanly inside the desktop work area, and
one-command dual split-screen workspace layouts.
"""
from __future__ import annotations

import os
from typing import Dict, List, Optional, Tuple


def _get_work_area() -> Tuple[int, int, int, int]:
    """Return (left, top, right, bottom) of the Windows desktop work area excluding taskbar."""
    if os.name != "nt":
        return (0, 0, 1920, 1040)
    try:
        import ctypes
        from ctypes import wintypes

        rect = wintypes.RECT()
        # SPI_GETWORKAREA = 0x0030
        if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
            return (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
    except Exception:
        pass
    return (0, 0, 1920, 1040)


def compute_snap_rect(
    side: str,
    work_area: Optional[Tuple[int, int, int, int]] = None,
) -> Tuple[int, int, int, int]:
    """Compute (x, y, width, height) for left, right, top, bottom, or full snap."""
    left, top, right, bottom = work_area or _get_work_area()
    w = max(400, right - left)
    h = max(300, bottom - top)
    s = (side or "left").strip().lower()
    if s in {"left", "baaye", "baye"}:
        return (left, top, w // 2, h)
    if s in {"right", "daaye", "daye"}:
        return (left + (w // 2), top, w - (w // 2), h)
    if s in {"top", "up", "upar"}:
        return (left, top, w, h // 2)
    if s in {"bottom", "down", "neeche"}:
        return (left, top + (h // 2), w, h - (h // 2))
    return (left, top, w, h)


def list_open_windows(limit: int = 30) -> Dict[str, object]:
    """Return visible top-level desktop windows with titles."""
    if os.name != "nt":
        return {"ok": True, "windows": [], "output": "Window listing is available on Windows desktop."}
    try:
        import ctypes

        user32 = ctypes.windll.user32
        windows: List[Dict[str, object]] = []
        enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def _cb(hwnd, _lparam):
            if user32.IsWindowVisible(hwnd):
                length = user32.GetWindowTextLengthW(hwnd)
                if length > 0:
                    buf = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(hwnd, buf, length + 1)
                    title = (buf.value or "").strip()
                    if title and title not in {"Program Manager", "Settings"}:
                        windows.append({"hwnd": int(hwnd), "title": title})
            return True

        user32.EnumWindows(enum_proc(_cb), 0)
        trimmed = windows[: max(1, int(limit))]
        titles = ", ".join(str(w["title"])[:40] for w in trimmed[:8])
        return {
            "ok": True,
            "windows": trimmed,
            "output": f"{len(trimmed)} windows khuli hain: {titles}" if trimmed else "Koi visible window nahi mili.",
        }
    except Exception as exc:
        return {"ok": False, "error": f"Windows list nahi mil paayi: {exc}"}


def _find_window(query: str) -> Optional[Dict[str, object]]:
    q = (query or "").strip().lower()
    if not q:
        return None
    aliases = {
        "vscode": "visual studio code",
        "vs code": "visual studio code",
        "code": "visual studio code",
        "chrome": "google chrome",
        "edge": "microsoft edge",
        "explorer": "file explorer",
    }
    search_terms = [q]
    if q in aliases:
        search_terms.append(aliases[q])
    listed = list_open_windows(limit=60)
    for w in listed.get("windows") or []:
        title_low = str(w.get("title") or "").lower()
        if any(term in title_low for term in search_terms):
            return w
    return None


def focus_window(query: str) -> Dict[str, object]:
    """Bring a matching open application window to the foreground."""
    if os.name != "nt":
        return {"ok": False, "error": "Window focus control Windows desktop par chalta hai."}
    hit = _find_window(query)
    if not hit:
        return {"ok": False, "error": f"'{query}' ki koi open window nahi mili, Boss."}
    try:
        import ctypes

        user32 = ctypes.windll.user32
        hwnd = int(hit["hwnd"])
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
        return {"ok": True, "title": hit["title"], "output": f"'{hit['title']}' ko focus kar diya, Boss."}
    except Exception as exc:
        return {"ok": False, "error": f"Window focus fail hui: {exc}"}


def snap_window(query: str, side: str = "left") -> Dict[str, object]:
    """Snap a matching open window to left/right/top/bottom/full of the desktop."""
    if os.name != "nt":
        return {"ok": False, "error": "Window snapping Windows desktop par chalta hai."}
    hit = _find_window(query)
    if not hit:
        return {"ok": False, "error": f"'{query}' ki koi open window nahi mili, Boss."}
    try:
        import ctypes

        user32 = ctypes.windll.user32
        hwnd = int(hit["hwnd"])
        x, y, w, h = compute_snap_rect(side)
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE (un-maximize so MoveWindow works)
        user32.MoveWindow(hwnd, x, y, w, h, True)
        user32.SetForegroundWindow(hwnd)
        return {
            "ok": True,
            "title": hit["title"],
            "rect": [x, y, w, h],
            "output": f"'{hit['title']}' ko {side} side snap kar diya, Boss.",
        }
    except Exception as exc:
        return {"ok": False, "error": f"Window snap fail hui: {exc}"}


def arrange_split_screen(left_app: str, right_app: str) -> Dict[str, object]:
    """Arrange two apps cleanly side-by-side (50% left, 50% right)."""
    l_res = snap_window(left_app, "left")
    r_res = snap_window(right_app, "right")
    if l_res.get("ok") and r_res.get("ok"):
        return {
            "ok": True,
            "output": f"Split-screen ready Boss: {left_app} left me aur {right_app} right me set kar diya.",
        }
    errs = [str(r.get("error")) for r in (l_res, r_res) if not r.get("ok")]
    return {"ok": False, "error": " | ".join(errs)}
