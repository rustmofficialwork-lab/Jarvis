"""Persistent Smart Alarm, Routine & Conditional Autonomous Mission Engine for JARVIS.

Supports:
1. Persistent Alarms across PC restarts (SQLite `missions` table).
2. Conditional Fallback Execution: "Subah 5 baje utha dena; agar 5 min tak respond na karu
   toh [fallback_command] khud execute kar dena."
3. Scheduled Autonomous Missions & Daily Routines: "Har roz subah 9 baje..."
"""
from __future__ import annotations

import datetime as _dt
import sqlite3
import threading
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional


class MissionScheduler:
    """SQLite-backed autonomous alarm & conditional mission scheduler."""

    def __init__(
        self,
        db_path: Path,
        *,
        on_notify: Optional[Callable[[str], None]] = None,
        on_execute_command: Optional[Callable[[str], str]] = None,
        poll_interval_sec: float = 2.0,
    ):
        self.db_path = Path(db_path)
        self.on_notify = on_notify
        self.on_execute_command = on_execute_command
        self.poll_interval_sec = max(0.5, float(poll_interval_sec))
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS missions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL DEFAULT 'alarm',
                    label TEXT NOT NULL,
                    trigger_ts REAL NOT NULL,
                    fallback_command TEXT NOT NULL DEFAULT '',
                    fallback_delay_sec INTEGER NOT NULL DEFAULT 300,
                    repeat_daily INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'pending',
                    ring_started_ts REAL NOT NULL DEFAULT 0,
                    last_result TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL
                )
                """
            )
            conn.commit()

    def schedule_mission(
        self,
        *,
        label: str,
        trigger_ts: float,
        kind: str = "alarm",
        fallback_command: str = "",
        fallback_delay_sec: int = 300,
        repeat_daily: bool = False,
    ) -> Dict[str, object]:
        clean_label = (label or "JARVIS Alarm").strip()[:200]
        clean_fb = (fallback_command or "").strip()[:400]
        now = time.time()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO missions
                    (kind, label, trigger_ts, fallback_command, fallback_delay_sec, repeat_daily, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (
                    kind if kind in {"alarm", "mission", "routine"} else "alarm",
                    clean_label,
                    float(trigger_ts),
                    clean_fb,
                    max(10, int(fallback_delay_sec)),
                    1 if repeat_daily else 0,
                    now,
                ),
            )
            mission_id = int(cur.lastrowid)
            conn.commit()
        fire_dt = _dt.datetime.fromtimestamp(trigger_ts)
        return {
            "ok": True,
            "id": mission_id,
            "kind": kind,
            "label": clean_label,
            "trigger_ts": float(trigger_ts),
            "trigger_time": fire_dt.strftime("%I:%M %p, %d %b").lstrip("0"),
            "fallback_command": clean_fb,
            "fallback_delay_sec": max(10, int(fallback_delay_sec)),
            "repeat_daily": bool(repeat_daily),
        }

    def list_missions(self, active_only: bool = True) -> List[Dict[str, object]]:
        with self._lock, self._connect() as conn:
            if active_only:
                rows = conn.execute(
                    "SELECT * FROM missions WHERE status IN ('pending', 'ringing') ORDER BY trigger_ts ASC LIMIT 30"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM missions ORDER BY id DESC LIMIT 30"
                ).fetchall()
        out: List[Dict[str, object]] = []
        for r in rows:
            fire_dt = _dt.datetime.fromtimestamp(float(r["trigger_ts"]))
            out.append({
                "id": int(r["id"]),
                "kind": str(r["kind"]),
                "label": str(r["label"]),
                "trigger_ts": float(r["trigger_ts"]),
                "trigger_time": fire_dt.strftime("%I:%M %p, %d %b").lstrip("0"),
                "fallback_command": str(r["fallback_command"]),
                "fallback_delay_sec": int(r["fallback_delay_sec"]),
                "repeat_daily": bool(r["repeat_daily"]),
                "status": str(r["status"]),
                "last_result": str(r["last_result"]),
            })
        return out

    def cancel_mission(self, mission_id: int) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE missions SET status = 'cancelled' WHERE id = ? AND status IN ('pending', 'ringing')",
                (int(mission_id),),
            )
            conn.commit()
            return cur.rowcount > 0

    def acknowledge_active_alarms(self) -> int:
        """Mark all currently ringing alarms as acknowledged (cancels their pending fallback task)."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT id, repeat_daily, trigger_ts FROM missions WHERE status = 'ringing'"
            ).fetchall()
            count = 0
            for r in rows:
                if r["repeat_daily"]:
                    next_ts = float(r["trigger_ts"]) + 86400.0
                    conn.execute(
                        "UPDATE missions SET status = 'pending', trigger_ts = ?, ring_started_ts = 0 WHERE id = ?",
                        (next_ts, int(r["id"])),
                    )
                else:
                    conn.execute(
                        "UPDATE missions SET status = 'acknowledged' WHERE id = ?",
                        (int(r["id"]),),
                    )
                count += 1
            conn.commit()
            return count

    def tick(self, now: Optional[float] = None) -> List[Dict[str, object]]:
        """Process due alarms, ringing fallback timeouts, and scheduled autonomous missions."""
        ts = float(time.time() if now is None else now)
        events: List[Dict[str, object]] = []

        with self._lock, self._connect() as conn:
            due_pending = conn.execute(
                "SELECT * FROM missions WHERE status = 'pending' AND trigger_ts <= ? ORDER BY trigger_ts ASC",
                (ts,),
            ).fetchall()
            ringing_rows = conn.execute(
                "SELECT * FROM missions WHERE status = 'ringing' ORDER BY ring_started_ts ASC"
            ).fetchall()

        # 1. Trigger newly due items
        for row in due_pending:
            mid = int(row["id"])
            kind = str(row["kind"])
            label = str(row["label"])
            fb_cmd = str(row["fallback_command"] or "").strip()
            repeat = bool(row["repeat_daily"])

            if kind == "alarm":
                if fb_cmd:
                    # Enter ringing state and wait for user acknowledgment before running fallback
                    with self._lock, self._connect() as conn:
                        conn.execute(
                            "UPDATE missions SET status = 'ringing', ring_started_ts = ? WHERE id = ?",
                            (ts, mid),
                        )
                        conn.commit()
                    msg = (
                        f"Alarm Boss! {label}. "
                        f"Agar aap respond nahi karenge toh main '{fb_cmd}' khud execute kar dunga."
                    )
                    if self.on_notify:
                        try:
                            self.on_notify(msg)
                        except Exception:
                            pass
                    events.append({"id": mid, "event": "alarm_ringing", "message": msg})
                else:
                    self._finish_or_reschedule(mid, float(row["trigger_ts"]), repeat, "done", "Alarm triggered")
                    msg = f"Alarm Boss! {label}."
                    if self.on_notify:
                        try:
                            self.on_notify(msg)
                        except Exception:
                            pass
                    events.append({"id": mid, "event": "alarm_fired", "message": msg})
            else:
                # Autonomous scheduled mission / daily routine
                result_text = ""
                if fb_cmd and self.on_execute_command:
                    try:
                        result_text = str(self.on_execute_command(fb_cmd) or "")[:400]
                    except Exception as exc:
                        result_text = f"Error: {exc}"
                self._finish_or_reschedule(mid, float(row["trigger_ts"]), repeat, "done", result_text)
                if result_text and self.on_notify:
                    try:
                        self.on_notify(f"Scheduled mission '{label}' complete: {result_text}")
                    except Exception:
                        pass
                events.append({"id": mid, "event": "mission_executed", "result": result_text})

        # 2. Check ringing alarms whose fallback timeout elapsed without user response
        for row in ringing_rows:
            mid = int(row["id"])
            ring_ts = float(row["ring_started_ts"] or 0.0)
            delay = int(row["fallback_delay_sec"] or 300)
            fb_cmd = str(row["fallback_command"] or "").strip()
            repeat = bool(row["repeat_daily"])
            if ring_ts > 0 and (ts - ring_ts) >= delay:
                result_text = ""
                if fb_cmd and self.on_execute_command:
                    try:
                        result_text = str(self.on_execute_command(fb_cmd) or "")[:400]
                    except Exception as exc:
                        result_text = f"Error: {exc}"
                self._finish_or_reschedule(mid, float(row["trigger_ts"]), repeat, "fallback_ran", result_text)
                if self.on_notify:
                    try:
                        self.on_notify(
                            f"Aapka response nahi aaya Boss, isliye maine '{fb_cmd}' automatically run kar diya. {result_text}"
                        )
                    except Exception:
                        pass
                events.append({"id": mid, "event": "fallback_executed", "command": fb_cmd, "result": result_text})

        return events

    def _finish_or_reschedule(
        self,
        mission_id: int,
        trigger_ts: float,
        repeat_daily: bool,
        final_status: str,
        last_result: str,
    ) -> None:
        with self._lock, self._connect() as conn:
            if repeat_daily:
                next_ts = trigger_ts + 86400.0
                now = time.time()
                while next_ts <= now:
                    next_ts += 86400.0
                conn.execute(
                    "UPDATE missions SET status = 'pending', trigger_ts = ?, ring_started_ts = 0, last_result = ? WHERE id = ?",
                    (next_ts, last_result[:400], int(mission_id)),
                )
            else:
                conn.execute(
                    "UPDATE missions SET status = ?, last_result = ? WHERE id = ?",
                    (final_status, last_result[:400], int(mission_id)),
                )
            conn.commit()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="jarvis-mission-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.wait(self.poll_interval_sec):
            try:
                self.tick()
            except Exception:
                continue
