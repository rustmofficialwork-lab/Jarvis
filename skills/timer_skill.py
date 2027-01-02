"""Background timer and reminder skill."""
from __future__ import annotations

import threading
import time
from typing import Dict, List, Optional

SKILL_DESCRIPTION = "Set non-blocking timers and natural spoken reminders."
SKILL_ACTIONS = ["set_timer", "set_reminder", "list_timers"]

_TIMERS_LOCK = threading.Lock()
_ACTIVE_TIMERS: List[Dict[str, object]] = []


def _format_duration_human(secs: int) -> str:
    if secs < 60:
        return f"{secs} second"
    if secs < 3600:
        mins = round(secs / 60)
        return f"{mins} minute"
    hrs = secs // 3600
    rem_m = (secs % 3600) // 60
    return f"{hrs} ghante {rem_m} minute" if rem_m else f"{hrs} ghante"


def set_timer(seconds: int, label: str = "Timer", context: Optional[Dict[str, object]] = None) -> Dict[str, object]:
    try:
        secs = max(1, min(86400, int(seconds)))
    except (TypeError, ValueError):
        return {"ok": False, "error": f"Invalid timer duration: {seconds}"}
    end_ts = time.time() + secs
    entry = {"label": label, "seconds": secs, "ends_at": end_ts, "done": False, "kind": "timer"}
    with _TIMERS_LOCK:
        _ACTIVE_TIMERS.append(entry)

    voice = context.get("voice") if context else None

    def _alert() -> None:
        with _TIMERS_LOCK:
            entry["done"] = True
        msg = f"Timer complete: {label}"
        if voice is not None:
            voice.speak(msg, blocking=False)
        else:
            print(f"[TIMER] {msg}")

    timer = threading.Timer(secs, _alert)
    timer.daemon = True
    timer.start()
    return {"ok": True, "output": f"Timer set for {secs} second(s): {label}"}


def set_reminder(seconds: int, message: str = "Reminder", context: Optional[Dict[str, object]] = None) -> Dict[str, object]:
    """Schedule a natural spoken reminder and notify the user out loud when due."""
    try:
        secs = max(1, min(86400, int(seconds)))
    except (TypeError, ValueError):
        return {"ok": False, "error": f"Invalid reminder duration: {seconds}"}
    clean_msg = (message or "Reminder").strip(" ?!.,।") or "Reminder"
    end_ts = time.time() + secs
    entry = {"label": clean_msg, "seconds": secs, "ends_at": end_ts, "done": False, "kind": "reminder"}
    with _TIMERS_LOCK:
        _ACTIVE_TIMERS.append(entry)

    voice = context.get("voice") if context else None
    cfg = context.get("config") if context else None
    title = getattr(cfg, "user_title", "Boss") if cfg is not None else "Boss"

    def _alert() -> None:
        with _TIMERS_LOCK:
            entry["done"] = True
        spoken = f"{title}, yaad dilana tha: {clean_msg}."
        if voice is not None:
            voice.speak(spoken, blocking=False)
        else:
            print(f"[REMINDER] {spoken}")

    timer = threading.Timer(secs, _alert)
    timer.daemon = True
    timer.start()
    human_dur = _format_duration_human(secs)
    return {
        "ok": True,
        "seconds": secs,
        "message": clean_msg,
        "output": f"Done {title}! {human_dur} baad yaad dila dunga: {clean_msg}.",
    }


def list_timers() -> Dict[str, object]:
    with _TIMERS_LOCK:
        pending = [dict(t) for t in _ACTIVE_TIMERS if not t["done"]]
    return {"ok": True, "timers": pending, "output": f"{len(pending)} active timer(s)."}
