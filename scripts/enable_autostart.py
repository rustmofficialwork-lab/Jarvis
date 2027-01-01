"""Enable or disable automatic background startup of JARVIS Floating Orb on login.

Usage:
    python scripts/enable_autostart.py          # Enable auto-start on login
    python scripts/enable_autostart.py --disable # Remove auto-start entry
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _windows_startup_file() -> Path:
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "JARVIS_Floating_Orb.vbs"


def _linux_autostart_file() -> Path:
    return Path.home() / ".config" / "autostart" / "jarvis-orb.desktop"


def enable_autostart(base_dir: Path = BASE_DIR) -> dict:
    """Create a per-user login auto-start entry for the JARVIS Floating Orb."""
    root = Path(base_dir).resolve()
    if os.name == "nt":
        target = _windows_startup_file()
        target.parent.mkdir(parents=True, exist_ok=True)
        launcher = root / "Launch_JARVIS.bat"
        if not launcher.exists():
            launcher = root / "Start_JARVIS.bat"
        vbs = (
            'Set WshShell = CreateObject("WScript.Shell")\n'
            f'WshShell.CurrentDirectory = "{root}"\n'
            f'WshShell.Run """{launcher}""", 0, False\n'
        )
        target.write_text(vbs, encoding="utf-8")
        return {"ok": True, "platform": "windows", "path": str(target)}

    target = _linux_autostart_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    py_exe = root / ".venv" / "bin" / "python"
    cmd = f'"{py_exe if py_exe.exists() else sys.executable}" "{root / "main.py"}" --gui'
    desktop = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=JARVIS Floating Orb\n"
        "Comment=Always-on JARVIS AI Floating Orb\n"
        f"Exec={cmd}\n"
        f"Path={root}\n"
        "Terminal=false\n"
        "X-GNOME-Autostart-enabled=true\n"
    )
    target.write_text(desktop, encoding="utf-8")
    return {"ok": True, "platform": sys.platform, "path": str(target)}


def disable_autostart() -> dict:
    """Remove the per-user login auto-start entry if present."""
    target = _windows_startup_file() if os.name == "nt" else _linux_autostart_file()
    removed = False
    if target.exists():
        target.unlink()
        removed = True
    return {"ok": True, "removed": removed, "path": str(target)}


def main() -> int:
    parser = argparse.ArgumentParser(description="Configure JARVIS Floating Orb auto-start on login.")
    parser.add_argument("--disable", action="store_true", help="Disable auto-start")
    args = parser.parse_args()
    res = disable_autostart() if args.disable else enable_autostart()
    print(res)
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
