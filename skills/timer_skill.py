"""Background timer and reminder skill."""
from __future__ import annotations

import threading
import time
from typing import Dict, List, Optional

SKILL_DESCRIPTION = "Set non-blocking timers and reminders."
SKILL_ACTIONS = ["set_timer", "list_timers"]

_TIMERS_LOCK = threading.Lock()
_ACTIVE_TIMERS: List[Dict[str, object]] = []


def set_timer(seconds: int, label: str = "Timer", context: Optional[Dict[str, object]] = None) -> Dict[str, object]:
    try:
        secs = max(1, min(86400, int(seconds)))
    except (TypeError, ValueError):
        return {"ok": False, "error": f"Invalid timer duration: {seconds}"}
    end_ts = time.time() + secs
    entry = {"label": label, "seconds": secs, "ends_at": end_ts, "done": False}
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


def list_timers() -> Dict[str, object]:
    with _TIMERS_LOCK:
        pending = [dict(t) for t in _ACTIVE_TIMERS if not t["done"]]
    return {"ok": True, "timers": pending, "output": f"{len(pending)} active timer(s)."}
