"""Safe Windows Auto-Start on Login manager (HKCU Run registry — no Admin rights required)."""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Dict, Optional

_RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
_VALUE_NAME = "JARVIS_AI_Assistant"


def resolve_launch_command(base_dir: Optional[Path] = None) -> str:
    """Resolve the cleanest hidden launch command for JARVIS on Windows."""
    root = Path(base_dir).resolve() if base_dir else Path.cwd().resolve()
    for exe_name in ("JARVIS.exe", "JARVIS-Launcher.exe"):
        for cand in (root / exe_name, root.parent / exe_name):
            if cand.exists():
                return f'"{cand}"'
    py_exe = Path(sys.executable).resolve()
    pyw = py_exe.with_name("pythonw.exe")
    runner = pyw if pyw.exists() else py_exe
    main_py = root / "main.py"
    return f'"{runner}" "{main_py}"'


def get_startup_enabled() -> bool:
    """Return True if JARVIS is currently registered to start automatically on Windows sign-in."""
    if os.name != "nt":
        return False
    try:
        import winreg  # type: ignore
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_REG_PATH, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, _VALUE_NAME)
            return bool(str(val or "").strip())
    except FileNotFoundError:
        return False
    except Exception:
        return False


def set_startup_enabled(enabled: bool, base_dir: Optional[Path] = None) -> Dict[str, object]:
    """Enable or disable automatic JARVIS launch on Windows login via HKCU Run key."""
    want = bool(enabled)
    cmd = resolve_launch_command(base_dir)
    if os.name != "nt":
        return {
            "ok": True,
            "enabled": want,
            "command": cmd,
            "simulated": True,
            "detail": "Saved preference (Windows Registry applies on Windows desktop).",
        }
    try:
        import winreg  # type: ignore
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_REG_PATH, 0, winreg.KEY_SET_VALUE) as key:
            if want:
                winreg.SetValueEx(key, _VALUE_NAME, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(key, _VALUE_NAME)
                except FileNotFoundError:
                    pass
        return {
            "ok": True,
            "enabled": want,
            "command": cmd if want else "",
            "detail": "Start with Windows ON" if want else "Start with Windows OFF",
        }
    except Exception as exc:
        return {"ok": False, "enabled": get_startup_enabled(), "error": f"Windows startup update fail hua: {exc}"}
