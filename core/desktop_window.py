"""Native Windows Desktop App Window (Edge WebView2 / App-Mode) & System Tray Icon.

Provides a proper standalone Windows desktop application experience without
heavy Electron/Chromium bundling:
- Primary window: Microsoft Edge/Chrome native ``--app=`` standalone window or
  ``pywebview`` (Edge WebView2) when installed, with no browser tabs or URL bar.
- System Tray icon (``pystray``): stays in the Windows notification tray with
  Open JARVIS App, Toggle Voice, and Quit controls.
- 100% headless-safe on Linux servers/CI.
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path
from typing import Callable, Optional

log = logging.getLogger("jarvis.desktop_window")


def find_app_mode_browser() -> Optional[str]:
    """Locate Microsoft Edge or Google Chrome for standalone frameless --app= windows."""
    if os.name == "nt":
        candidates = [
            Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Google" / "Chrome" / "Application" / "chrome.exe",
            Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Google" / "Chrome" / "Application" / "chrome.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
        ]
        for path in candidates:
            if path.is_file():
                return str(path)
    for exe in ("msedge", "microsoft-edge", "google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(exe)
        if found:
            return found
    return None


def open_native_app_window(
    url: str,
    title: str = "JARVIS AI Assistant",
    width: int = 1120,
    height: int = 740,
    data_dir: Optional[Path] = None,
) -> dict:
    """Open JARVIS in a proper standalone desktop app window (no browser tabs/address bar)."""
    clean_url = (url or "").strip()
    if not clean_url.startswith(("http://", "https://")):
        return {"ok": False, "error": "Invalid app URL."}

    # 1. Preferred: dedicated native Edge/Chrome --app= window with isolated app profile
    browser_exe = find_app_mode_browser()
    if browser_exe:
        cmd = [
            browser_exe,
            f"--app={clean_url}",
            f"--window-size={int(width)},{int(height)}",
            "--disable-extensions",
        ]
        if data_dir is not None:
            profile_dir = Path(data_dir) / "desktop_app_profile"
            try:
                profile_dir.mkdir(parents=True, exist_ok=True)
                cmd.append(f"--user-data-dir={profile_dir}")
            except OSError:
                pass
        try:
            kwargs: dict = {
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL,
            }
            if os.name == "nt":
                kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW for helper spawn
            subprocess.Popen(cmd, shell=False, **kwargs)
            return {"ok": True, "engine": "native-app-mode", "url": clean_url}
        except OSError as exc:
            log.debug("Native --app= window launch failed: %s", exc)

    # 2. Fallback: default system browser
    try:
        if webbrowser.open(clean_url):
            return {"ok": True, "engine": "browser", "url": clean_url}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": False, "error": "Could not open JARVIS desktop window."}


class DesktopTrayIcon:
    """Optional OS System Tray icon (Windows/macOS/Linux) with Open, Voice, and Quit menu."""

    def __init__(
        self,
        enabled: bool = True,
        icon_path: Optional[Path] = None,
        on_open_app: Optional[Callable[[], None]] = None,
        on_toggle_voice: Optional[Callable[[], None]] = None,
        on_quit: Optional[Callable[[], None]] = None,
    ) -> None:
        self.enabled = enabled
        self.icon_path = Path(icon_path) if icon_path else None
        self.on_open_app = on_open_app
        self.on_toggle_voice = on_toggle_voice
        self.on_quit = on_quit
        self._icon = None
        self._thread: Optional[threading.Thread] = None
        self.available = False

    def _load_image(self):
        from PIL import Image
        if self.icon_path and self.icon_path.exists():
            return Image.open(self.icon_path).resize((64, 64))
        from core.hud import _render_orb_pil
        return _render_orb_pil(64, 0.8, 0.65, "#00d9ff", "#074b72", "#67e8f9", "#050b14", "IDLE")

    def start(self) -> bool:
        if not self.enabled:
            return False
        if self._thread and self._thread.is_alive():
            return self.available
        try:
            import pystray  # type: ignore
            image = self._load_image()
        except Exception:
            self.available = False
            return False

        def _bg(cb: Optional[Callable[[], None]]) -> None:
            if not cb:
                return
            threading.Thread(target=cb, name="jarvis-tray-action", daemon=True).start()

        menu = pystray.Menu(
            pystray.MenuItem("Open JARVIS App", lambda _i, _m: _bg(self.on_open_app), default=True),
            pystray.MenuItem("Toggle Voice Listening", lambda _i, _m: _bg(self.on_toggle_voice)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit JARVIS", lambda _i, _m: _bg(self.on_quit)),
        )
        self._icon = pystray.Icon("JARVIS", image, "JARVIS AI Assistant", menu)
        self.available = True
        self._thread = threading.Thread(target=self._icon.run, name="jarvis-tray", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        icon = self._icon
        self._icon = None
        self.available = False
        if icon is not None:
            try:
                icon.stop()
            except Exception:
                pass
