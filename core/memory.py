"""3-Layer SQLite Memory Engine for JARVIS v4.

Layers:
1. Short-term: active conversation sliding window and current task context.
2. Long-term: user preferences, routines, and persistent facts.
3. Episodic: command outcomes, errors, fixes, and user corrections.

Also promotes frequently repeated successful commands into learned offline reflexes.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from collections import deque
from contextlib import closing
from pathlib import Path
from typing import Deque, Dict, List, Optional


def _tokenize(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-zA-Z0-9\u0900-\u097F]+", text.lower()) if len(w) > 1}


class MemoryEngine:
    def __init__(
        self,
        db_path: Path,
        learned_reflexes_path: Optional[Path] = None,
        short_term_limit: int = 24,
        promotion_threshold: int = 3,
    ):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.learned_reflexes_path = learned_reflexes_path or (self.db_path.parent / "learned_reflexes.json")
        self.short_term: Deque[Dict[str, str]] = deque(maxlen=short_term_limit)
        self.active_task: str = ""
        self.promotion_threshold = max(2, promotion_threshold)
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(str(self.db_path), timeout=5.0)

    def _init_db(self) -> None:
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS long_term (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    category TEXT DEFAULT 'preference',
                    updated_at REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS episodic (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    command TEXT NOT NULL,
                    route TEXT,
                    outcome TEXT,
                    success INTEGER NOT NULL,
                    error_text TEXT DEFAULT '',
                    fix_note TEXT DEFAULT '',
                    correction TEXT DEFAULT '',
                    created_at REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS command_freq (
                    normalized_cmd TEXT PRIMARY KEY,
                    sample_cmd TEXT NOT NULL,
                    action_route TEXT NOT NULL,
                    action_payload TEXT DEFAULT '',
                    count INTEGER NOT NULL,
                    promoted INTEGER DEFAULT 0,
                    last_seen REAL NOT NULL
                )
                """
            )

    # --- Short-term ---
    def add_turn(self, role: str, content: str) -> None:
        with self._lock:
            self.short_term.append({"role": role, "content": content, "ts": str(time.time())})

    def recent_turns(self, limit: int = 10) -> List[Dict[str, str]]:
        with self._lock:
            return list(self.short_term)[-limit:]

    # --- Long-term ---
    def set_preference(self, key: str, value: str, category: str = "preference") -> None:
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO long_term (key, value, category, updated_at)
                VALUES (?, ?, ?, ?)
                """,
                (key.strip().lower(), value.strip(), category, time.time()),
            )

    def get_preference(self, key: str, default: Optional[str] = None) -> Optional[str]:
        with self._lock, closing(self._connect()) as conn, conn:
            row = conn.execute("SELECT value FROM long_term WHERE key = ?", (key.strip().lower(),)).fetchone()
            return row[0] if row else default

    def all_preferences(self) -> Dict[str, str]:
        with self._lock, closing(self._connect()) as conn, conn:
            rows = conn.execute("SELECT key, value FROM long_term ORDER BY updated_at DESC").fetchall()
            return {k: v for k, v in rows}

    # --- Episodic ---
    def record_episode(
        self,
        command: str,
        route: str,
        outcome: str,
        success: bool,
        error_text: str = "",
        fix_note: str = "",
        correction: str = "",
    ) -> int:
        now = time.time()
        with self._lock, closing(self._connect()) as conn, conn:
            cur = conn.execute(
                """
                INSERT INTO episodic (command, route, outcome, success, error_text, fix_note, correction, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (command, route, outcome[:1000], 1 if success else 0, error_text[:1000], fix_note[:500], correction[:500], now),
            )
            ep_id = int(cur.lastrowid)
        if success and route in {"reflex", "skill"}:
            self._track_frequency(command, route, outcome)
        return ep_id

    def record_correction(self, command: str, correction: str) -> None:
        self.record_episode(
            command=command,
            route="user_correction",
            outcome="Corrected by user",
            success=True,
            correction=correction,
        )

    def find_relevant_episodes(self, query: str, limit: int = 4) -> List[Dict[str, object]]:
        q_tokens = _tokenize(query)
        if not q_tokens:
            return []
        with self._lock, closing(self._connect()) as conn, conn:
            rows = conn.execute(
                """
                SELECT id, command, route, outcome, success, error_text, fix_note, correction
                FROM episodic
                ORDER BY id DESC
                LIMIT 200
                """
            ).fetchall()
        scored = []
        for row in rows:
            hay = f"{row[1]} {row[5]} {row[6]} {row[7]}"
            h_tokens = _tokenize(hay)
            overlap = len(q_tokens & h_tokens)
            if overlap > 0:
                score = overlap / max(1, len(q_tokens))
                scored.append(
                    (
                        score,
                        {
                            "id": row[0],
                            "command": row[1],
                            "route": row[2],
                            "outcome": row[3],
                            "success": bool(row[4]),
                            "error_text": row[5],
                            "fix_note": row[6],
                            "correction": row[7],
                        },
                    )
                )
        scored.sort(key=lambda x: x[0], reverse=True)
        return [item for _, item in scored[:limit]]

    # --- Offline Reflex Promotion ---
    def _track_frequency(self, command: str, route: str, payload: str) -> None:
        norm = " ".join(re.findall(r"[a-zA-Z0-9\u0900-\u097F]+", command.lower()))
        if len(norm) < 3:
            return
        now = time.time()
        promote_now = False
        with self._lock, closing(self._connect()) as conn, conn:
            row = conn.execute(
                "SELECT count, promoted FROM command_freq WHERE normalized_cmd = ?",
                (norm,),
            ).fetchone()
            if row:
                count = int(row[0]) + 1
                promoted = int(row[1])
                conn.execute(
                    "UPDATE command_freq SET count = ?, last_seen = ?, sample_cmd = ? WHERE normalized_cmd = ?",
                    (count, now, command, norm),
                )
                if count >= self.promotion_threshold and not promoted:
                    conn.execute("UPDATE command_freq SET promoted = 1 WHERE normalized_cmd = ?", (norm,))
                    promote_now = True
            else:
                conn.execute(
                    """
                    INSERT INTO command_freq (normalized_cmd, sample_cmd, action_route, action_payload, count, promoted, last_seen)
                    VALUES (?, ?, ?, ?, 1, 0, ?)
                    """,
                    (norm, command, route, payload[:300], now),
                )
        if promote_now:
            self._append_learned_reflex(norm, route, payload[:300])

    def _append_learned_reflex(self, trigger: str, route: str, response: str) -> None:
        with self._lock:
            try:
                existing: List[Dict[str, str]] = []
                if self.learned_reflexes_path.exists():
                    try:
                        raw = json.loads(self.learned_reflexes_path.read_text(encoding="utf-8"))
                        if isinstance(raw, list):
                            existing = raw
                    except (OSError, json.JSONDecodeError):
                        existing = []
                if not any(r.get("trigger") == trigger for r in existing):
                    existing.append(
                        {
                            "trigger": trigger,
                            "route": route,
                            "cached_response": response,
                            "promoted_at": str(time.time()),
                        }
                    )
                    self.learned_reflexes_path.parent.mkdir(parents=True, exist_ok=True)
                    tmp = self.learned_reflexes_path.with_suffix(".tmp")
                    tmp.write_text(json.dumps(existing, indent=2, ensure_ascii=False), encoding="utf-8")
                    tmp.replace(self.learned_reflexes_path)
            except OSError:
                pass

    def stats(self) -> Dict[str, int]:
        with self._lock, closing(self._connect()) as conn, conn:
            lt = conn.execute("SELECT COUNT(*) FROM long_term").fetchone()[0]
            ep = conn.execute("SELECT COUNT(*) FROM episodic").fetchone()[0]
            promo = conn.execute("SELECT COUNT(*) FROM command_freq WHERE promoted = 1").fetchone()[0]
        return {
            "short_term_turns": len(self.short_term),
            "long_term_items": int(lt),
            "episodic_items": int(ep),
            "promoted_reflexes": int(promo),
        }
