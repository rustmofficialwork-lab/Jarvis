"""Voice-Created Custom Routines for JARVIS (SQLite-backed multi-step protocols).

Lets users teach JARVIS new routines naturally in Hinglish or English:
  "Jab main 'Trading Mode' bolu toh Chrome kholo, volume 30% karo aur Notepad kholo"
  "When I say study mode open vscode and mute volume"
Every saved step is validated against core.safety.classify_command before storage.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from core.safety import classify_command


def _normalize_trigger(phrase: str) -> str:
    clean = re.sub(r"[\"'`]+", "", (phrase or "").strip().lower())
    clean = re.sub(r"\s+", " ", clean).strip(" ?!.,:।")
    return clean


def parse_routine_creation_command(text: str) -> Optional[Tuple[str, List[str]]]:
    """Parse a natural Hinglish/English voice instruction to create a multi-step routine."""
    raw = (text or "").strip()
    if not raw or len(raw) > 400:
        return None

    patterns = (
        r"(?:jab\s+(?:main|mai)\s+(?:bolu|bolun|kahun|kahu|boloon)\s+(?:ki\s+)?)['\"]?([^'\",:]{2,40}?)['\"]?\s+(?:toh|to|tab)\s+(.+)$",
        r"(?:jab\s+(?:main|mai)\s+)['\"]?([^'\",:]{2,40}?)['\"]?\s+(?:bolu|bolun|kahun|kahu|boloon)\s+(?:toh|to|tab)\s+(.+)$",
        r"(?:when\s+i\s+say\s+)['\"]?([^'\",:]{2,40}?)['\"]?(?:\s*,\s*|\s+(?:then\s+)?)(?:please\s+)?(.+)$",
        r"(?:create|save|add|make)\s+(?:a\s+)?(?:custom\s+)?routine\s+['\"]?([^'\":]{2,40}?)['\"]?\s*[:\-]\s*(.+)$",
    )
    trigger = ""
    steps_raw = ""
    for pat in patterns:
        m = re.search(pat, raw, flags=re.IGNORECASE)
        if m:
            trigger = m.group(1).strip(" '\".,:!?।")
            steps_raw = m.group(2).strip(" .!?।")
            break
    if not trigger or not steps_raw:
        return None

    raw_parts = re.split(r"\s*(?:,|;|\b(?:aur\s+phir|and\s+then|aur|and|then)\b)\s*", steps_raw, flags=re.IGNORECASE)
    steps = [p.strip(" .!?।") for p in raw_parts if len(p.strip(" .!?।")) >= 2][:8]
    if not steps:
        return None
    return (trigger, steps)


class CustomRoutineStore:
    """SQLite persistence layer for user-created custom voice routines."""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=8.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS custom_routines (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    trigger_phrase TEXT NOT NULL UNIQUE,
                    display_name TEXT NOT NULL,
                    steps_json TEXT NOT NULL,
                    run_count INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL
                )
                """
            )
            conn.commit()

    def save_routine(self, trigger_phrase: str, steps: List[str], display_name: str = "") -> Dict[str, object]:
        norm = _normalize_trigger(trigger_phrase)
        if len(norm) < 2:
            return {"ok": False, "error": "Routine ka naam kam se kam 2 letters ka hona chahiye."}
        clean_steps = [str(s).strip() for s in (steps or []) if str(s).strip()][:8]
        if not clean_steps:
            return {"ok": False, "error": "Routine me kam se kam 1 action hona chahiye."}

        for step in clean_steps:
            verdict = classify_command(step)
            if not verdict.allowed:
                return {
                    "ok": False,
                    "error": f"Safety policy blocked step '{step}': {'; '.join(verdict.reasons)}",
                }

        name = (display_name or trigger_phrase).strip() or norm.title()
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO custom_routines (trigger_phrase, display_name, steps_json, run_count, created_at)
                VALUES (?, ?, ?, 0, ?)
                ON CONFLICT(trigger_phrase) DO UPDATE SET
                    display_name = excluded.display_name,
                    steps_json = excluded.steps_json
                """,
                (norm, name, json.dumps(clean_steps, ensure_ascii=False), now),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM custom_routines WHERE trigger_phrase = ?", (norm,)).fetchone()
        return {
            "ok": True,
            "id": int(row["id"]) if row else 0,
            "trigger": norm,
            "name": name,
            "steps": clean_steps,
            "output": f"Routine '{name}' save kar liya Boss ({len(clean_steps)} steps). Ab kabhi bhi '{name}' boliye!",
        }

    def list_routines(self, limit: int = 30) -> List[Dict[str, object]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT id, trigger_phrase, display_name, steps_json, run_count, created_at "
                "FROM custom_routines ORDER BY run_count DESC, created_at DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
        out: List[Dict[str, object]] = []
        for r in rows:
            try:
                steps = json.loads(str(r["steps_json"]))
            except Exception:
                steps = []
            out.append({
                "id": int(r["id"]),
                "trigger": str(r["trigger_phrase"]),
                "name": str(r["display_name"]),
                "steps": steps if isinstance(steps, list) else [],
                "run_count": int(r["run_count"]),
            })
        return out

    def find_matching_routine(self, text: str) -> Optional[Dict[str, object]]:
        norm = _normalize_trigger(text)
        if not norm:
            return None
        # Strip optional wrapper verbs like "run <name>", "<name> chalao", "<name> on karo"
        stripped = re.sub(r"^(?:run|start|activate|chala(?:o)?|lagao)\s+", "", norm)
        stripped = re.sub(r"\s+(?:chalao|chala\s+do|on\s+karo|start\s+karo|lagao)$", "", stripped).strip()
        candidates = {norm, stripped}
        for r in self.list_routines(limit=50):
            if r["trigger"] in candidates:
                return r
        return None

    def mark_executed(self, routine_id: int) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE custom_routines SET run_count = run_count + 1 WHERE id = ?",
                (int(routine_id),),
            )
            conn.commit()

    def delete_routine(self, key: str | int) -> bool:
        with self._lock, self._connect() as conn:
            if isinstance(key, int) or str(key).strip().isdigit():
                cur = conn.execute("DELETE FROM custom_routines WHERE id = ?", (int(key),))
            else:
                norm = _normalize_trigger(str(key))
                cur = conn.execute("DELETE FROM custom_routines WHERE trigger_phrase = ?", (norm,))
            conn.commit()
            return cur.rowcount > 0
