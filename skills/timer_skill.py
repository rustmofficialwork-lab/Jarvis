"""Background timer and persistent SQLite-backed spoken reminder skill."""
from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional

SKILL_DESCRIPTION = "Set non-blocking timers and persistent spoken reminders that survive restarts."
SKILL_ACTIONS = ["set_timer", "set_reminder", "list_timers", "list_reminders"]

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


def _reminder_db_path(context: Optional[Dict[str, object]]) -> Optional[Path]:
    if not context:
        return None
    cfg = context.get("config")
    data_dir = getattr(cfg, "data_dir", None) if cfg is not None else None
    if data_dir:
        return Path(data_dir) / "jarvis.db"
    return None


def _init_reminders_db(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(db_path), timeout=5.0) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS reminders ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "message TEXT NOT NULL, "
            "due_ts REAL NOT NULL, "
            "done INTEGER NOT NULL DEFAULT 0, "
            "created_at REAL NOT NULL)"
        )
        conn.commit()


def _db_insert_reminder(db_path: Path, message: str, due_ts: float) -> Optional[int]:
    try:
        _init_reminders_db(db_path)
        with sqlite3.connect(str(db_path), timeout=5.0) as conn:
            cur = conn.execute(
                "INSERT INTO reminders (message, due_ts, done, created_at) VALUES (?, ?, 0, ?)",
                (message, float(due_ts), time.time()),
            )
            conn.commit()
            return int(cur.lastrowid) if cur.lastrowid is not None else None
    except Exception:
        return None


def _db_mark_done(db_path: Optional[Path], reminder_id: Optional[int]) -> None:
    if db_path is None or reminder_id is None:
        return
    try:
        with sqlite3.connect(str(db_path), timeout=5.0) as conn:
            conn.execute("UPDATE reminders SET done = 1 WHERE id = ?", (int(reminder_id),))
            conn.commit()
    except Exception:
        pass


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


def _schedule_reminder_entry(
    *,
    secs: int,
    clean_msg: str,
    end_ts: float,
    db_path: Optional[Path],
    reminder_id: Optional[int],
    context: Optional[Dict[str, object]],
    overdue: bool = False,
) -> Dict[str, object]:
    entry = {
        "id": reminder_id,
        "label": clean_msg,
        "seconds": secs,
        "ends_at": end_ts,
        "done": False,
        "kind": "reminder",
    }
    with _TIMERS_LOCK:
        _ACTIVE_TIMERS.append(entry)

    voice = context.get("voice") if context else None
    cfg = context.get("config") if context else None
    title = getattr(cfg, "user_title", "Boss") if cfg is not None else "Boss"

    def _alert() -> None:
        with _TIMERS_LOCK:
            entry["done"] = True
        _db_mark_done(db_path, reminder_id)
        prefix = "ek pending reminder tha" if overdue else "yaad dilana tha"
        spoken = f"{title}, {prefix}: {clean_msg}."
        if voice is not None:
            voice.speak(spoken, blocking=False)
        else:
            print(f"[REMINDER] {spoken}")

    timer = threading.Timer(max(1, int(secs)), _alert)
    timer.daemon = True
    timer.start()
    return entry


def set_reminder(seconds: int, message: str = "Reminder", context: Optional[Dict[str, object]] = None) -> Dict[str, object]:
    """Schedule a persistent spoken reminder saved in SQLite so it survives restarts."""
    try:
        secs = max(1, min(86400 * 7, int(seconds)))
    except (TypeError, ValueError):
        return {"ok": False, "error": f"Invalid reminder duration: {seconds}"}
    clean_msg = (message or "Reminder").strip(" ?!.,।") or "Reminder"
    end_ts = time.time() + secs
    db_path = _reminder_db_path(context)
    reminder_id = _db_insert_reminder(db_path, clean_msg, end_ts) if db_path else None

    _schedule_reminder_entry(
        secs=secs,
        clean_msg=clean_msg,
        end_ts=end_ts,
        db_path=db_path,
        reminder_id=reminder_id,
        context=context,
    )
    cfg = context.get("config") if context else None
    title = getattr(cfg, "user_title", "Boss") if cfg is not None else "Boss"
    human_dur = _format_duration_human(secs)
    return {
        "ok": True,
        "id": reminder_id,
        "seconds": secs,
        "message": clean_msg,
        "output": f"Done {title}! {human_dur} baad yaad dila dunga: {clean_msg}.",
    }


def restore_pending_reminders(context: Optional[Dict[str, object]] = None) -> int:
    """Reload unfired reminders from SQLite on JARVIS startup and re-arm their timers."""
    db_path = _reminder_db_path(context)
    if db_path is None or not db_path.exists():
        return 0
    restored = 0
    now = time.time()
    try:
        _init_reminders_db(db_path)
        with sqlite3.connect(str(db_path), timeout=5.0) as conn:
            rows = conn.execute(
                "SELECT id, message, due_ts FROM reminders WHERE done = 0 ORDER BY due_ts ASC LIMIT 50"
            ).fetchall()
        for rid, msg, due_ts in rows:
            remaining = float(due_ts) - now
            if remaining < -86400:
                _db_mark_done(db_path, int(rid))
                continue
            if remaining <= 0:
                _schedule_reminder_entry(
                    secs=3,
                    clean_msg=str(msg),
                    end_ts=float(due_ts),
                    db_path=db_path,
                    reminder_id=int(rid),
                    context=context,
                    overdue=True,
                )
            else:
                _schedule_reminder_entry(
                    secs=max(1, int(remaining)),
                    clean_msg=str(msg),
                    end_ts=float(due_ts),
                    db_path=db_path,
                    reminder_id=int(rid),
                    context=context,
                )
            restored += 1
    except Exception:
        return restored
    return restored


def list_reminders(context: Optional[Dict[str, object]] = None) -> Dict[str, object]:
    """List all pending reminders from SQLite (or in-memory fallback)."""
    db_path = _reminder_db_path(context)
    now = time.time()
    items: List[Dict[str, object]] = []
    if db_path is not None and db_path.exists():
        try:
            _init_reminders_db(db_path)
            with sqlite3.connect(str(db_path), timeout=5.0) as conn:
                rows = conn.execute(
                    "SELECT id, message, due_ts FROM reminders WHERE done = 0 ORDER BY due_ts ASC LIMIT 20"
                ).fetchall()
            for rid, msg, due_ts in rows:
                rem_sec = max(0, int(float(due_ts) - now))
                items.append({"id": int(rid), "message": str(msg), "remaining_sec": rem_sec})
        except Exception:
            pass
    if not items:
        with _TIMERS_LOCK:
            for t in _ACTIVE_TIMERS:
                if not t.get("done") and t.get("kind") == "reminder":
                    rem_sec = max(0, int(float(t.get("ends_at", now)) - now))
                    items.append({"id": t.get("id"), "message": str(t.get("label")), "remaining_sec": rem_sec})
    if not items:
        return {"ok": True, "reminders": [], "output": "Abhi koi pending reminder nahi hai Boss."}
    lines = [f"{i}. {it['message']} ({_format_duration_human(int(it['remaining_sec']))} bache hain)" for i, it in enumerate(items, 1)]
    return {"ok": True, "reminders": items, "output": "Pending reminders: " + "; ".join(lines)}


def list_timers() -> Dict[str, object]:
    with _TIMERS_LOCK:
        pending = [dict(t) for t in _ACTIVE_TIMERS if not t["done"]]
    return {"ok": True, "timers": pending, "output": f"{len(pending)} active timer(s)."}
