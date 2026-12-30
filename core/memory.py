"""3-Layer SQLite Memory Engine for JARVIS v5.1.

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


_SENSITIVE_MEMORY_KEY = re.compile(
    r"\b(?:password|passwd|passcode|secret|token|api[_ -]?key|access[_ -]?token|"
    r"refresh[_ -]?token|auth(?:orization)?|credential|private[_ -]?key|pin)\b",
    re.IGNORECASE,
)
_SENSITIVE_MEMORY_VALUE = re.compile(
    r"(?:\bsk-[A-Za-z0-9_-]{12,}\b|\bgh[pousr]_[A-Za-z0-9]{20,}\b|"
    r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b|\bbearer\s+\S{8,}\b|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----)",
    re.IGNORECASE,
)


def is_sensitive_memory(text: str) -> bool:
    """Identify credential-like memory requests before they reach persistent storage."""
    return bool(_SENSITIVE_MEMORY_KEY.search(text or "") or _SENSITIVE_MEMORY_VALUE.search(text or ""))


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
        from core.db import open_db
        return open_db(self.db_path, timeout=5.0)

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
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS conversation_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at REAL NOT NULL
                )
                """
            )
        self._restore_short_term()

    # --- Short-term ---
    def _restore_short_term(self) -> None:
        limit = self.short_term.maxlen
        if limit == 0:
            return
        with self._lock, closing(self._connect()) as conn, conn:
            rows = conn.execute(
                """
                SELECT role, content, created_at
                FROM conversation_history
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit if limit is not None else -1,),
            ).fetchall()
        for role, content, created_at in reversed(rows):
            if not is_sensitive_memory(content):
                self.short_term.append({"role": role, "content": content, "ts": str(created_at)})

    def add_turn(self, role: str, content: str) -> None:
        if is_sensitive_memory(content):
            return
        created_at = time.time()
        turn = {"role": role, "content": content, "ts": str(created_at)}
        with self._lock:
            with closing(self._connect()) as conn, conn:
                conn.execute(
                    "INSERT INTO conversation_history (role, content, created_at) VALUES (?, ?, ?)",
                    (role, content, created_at),
                )
                limit = self.short_term.maxlen
                if limit is not None:
                    conn.execute(
                        """
                        DELETE FROM conversation_history
                        WHERE id NOT IN (
                            SELECT id FROM conversation_history ORDER BY id DESC LIMIT ?
                        )
                        """,
                        (limit,),
                    )
            self.short_term.append(turn)

    def recent_turns(self, limit: int = 10) -> List[Dict[str, str]]:
        with self._lock:
            return list(self.short_term)[-limit:]

    # --- Long-term ---
    def set_preference(self, key: str, value: str, category: str = "preference") -> None:
        if is_sensitive_memory(f"{key}={value}"):
            raise ValueError("Sensitive credentials cannot be stored as preferences.")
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
        if any(is_sensitive_memory(value) for value in (command, outcome, error_text, fix_note, correction)):
            return 0
        now = time.time()
        outcome_trim = outcome[:1000]
        error_trim = error_text[:1000]
        fix_trim = fix_note[:500]
        corr_trim = correction[:500]
        succ_int = 1 if success else 0
        with self._lock, closing(self._connect()) as conn, conn:
            dup = conn.execute(
                """
                SELECT id FROM episodic
                WHERE command = ? AND route = ? AND outcome = ? AND success = ? AND correction = ?
                  AND created_at >= ?
                ORDER BY created_at DESC LIMIT 1
                """,
                (command, route, outcome_trim, succ_int, corr_trim, now - (30 * 86400)),
            ).fetchone()
            if dup:
                ep_id = int(dup[0])
                conn.execute("UPDATE episodic SET created_at = ? WHERE id = ?", (now, ep_id))
            else:
                cur = conn.execute(
                    """
                    INSERT INTO episodic (command, route, outcome, success, error_text, fix_note, correction, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (command, route, outcome_trim, succ_int, error_trim, fix_trim, corr_trim, now),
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
            if any(is_sensitive_memory(str(value or "")) for value in (row[1], row[3], row[5], row[6], row[7])):
                continue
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

    def delete_preference(self, key: str) -> bool:
        """Delete a user-approved long-term memory preference by key."""
        with self._lock, closing(self._connect()) as conn, conn:
            cur = conn.execute("DELETE FROM long_term WHERE key = ?", (key.strip(),))
            return cur.rowcount > 0

    def delete_episode(self, episode_id: int) -> bool:
        """Delete a specific episodic memory record by ID."""
        with self._lock, closing(self._connect()) as conn, conn:
            cur = conn.execute("DELETE FROM episodic WHERE id = ?", (int(episode_id),))
            return cur.rowcount > 0

    def clear_short_term(self) -> int:
        """Clear in-memory short-term conversation context and return removed count."""
        with self._lock:
            count = len(self.short_term)
            self.short_term.clear()
            return count

    def list_episodes(self, limit: int = 20) -> List[Dict[str, object]]:
        """List recent episodic records for user review or Control Center management."""
        lim = max(1, min(int(limit), 200))
        with self._lock, closing(self._connect()) as conn, conn:
            rows = conn.execute(
                """
                SELECT id, command, route, outcome, success, correction, created_at
                FROM episodic
                ORDER BY created_at DESC LIMIT ?
                """,
                (lim,),
            ).fetchall()
        return [
            {
                "id": int(r[0]),
                "command": str(r[1]),
                "route": str(r[2]),
                "outcome": str(r[3]),
                "success": bool(r[4]),
                "correction": str(r[5]),
                "created_at": float(r[6]),
            }
            for r in rows
        ]

    def prune_expired(self, max_age_days: int = 90) -> Dict[str, int]:
        """Remove non-correction episodic entries older than max_age_days."""
        cutoff = time.time() - (max(1, int(max_age_days)) * 86400)
        with self._lock, closing(self._connect()) as conn, conn:
            cur = conn.execute(
                "DELETE FROM episodic WHERE route != 'user_correction' AND created_at < ?",
                (cutoff,),
            )
            deleted = int(cur.rowcount)
        return {"deleted_episodes": deleted, "max_age_days": max(1, int(max_age_days))}
