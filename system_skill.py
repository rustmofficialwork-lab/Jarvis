"""System control & telemetry skill (cross-platform with safe fallbacks)."""
from __future__ import annotations

import datetime
import os
import subprocess
from typing import Dict

from core.desktop_automation import open_application
from core.proactive import collect_system_metrics
from core.vision import capture_screenshot

SKILL_DESCRIPTION = "Time, date, battery/RAM/CPU status, open apps, volume, lock PC, screenshot."
SKILL_ACTIONS = ["get_time", "get_date", "system_status", "open_app", "set_volume", "lock_pc", "screenshot"]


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


def set_volume(level: int) -> Dict[str, object]:
    try:
        lvl = max(0, min(100, int(level)))
    except (TypeError, ValueError):
        return {"ok": False, "error": f"Invalid volume level: {level}"}
    if os.name == "nt":
        try:
            steps = lvl // 2
            up_cmd = f"1..{steps} | ForEach-Object {{ $w.SendKeys([char]175) }}" if steps > 0 else ""
            # Windows volume adjustment via PowerShell (avoid 1..0 which counts down 2x on mute!)
            subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-WindowStyle",
                    "Hidden",
                    "-Command",
                    f"$w = New-Object -ComObject WScript.Shell; "
                    f"1..50 | ForEach-Object {{ $w.SendKeys([char]174) }}; {up_cmd}",
                ],
                capture_output=True,
                timeout=10,
                creationflags=0x08000000,
                check=False,
            )
            return {"ok": True, "output": f"Volume set to ~{lvl}%."}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
    return {"ok": True, "output": f"Volume command acknowledged ({lvl}%) — native OS mixer hook available on Windows."}


def lock_pc() -> Dict[str, object]:
    if os.name == "nt":
        try:
            subprocess.run(["rundll32.exe", "user32.dll,LockWorkStation"], check=False, timeout=5, creationflags=0x08000000)
            return {"ok": True, "output": "PC locked."}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
    return {"ok": False, "error": "Automatic lock command is configured for Windows."}


def screenshot() -> Dict[str, object]:
    res = capture_screenshot()
    if res.get("ok"):
        return {**res, "output": f"Screenshot saved to {res['path']}"}
    return res
