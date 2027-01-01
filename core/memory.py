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
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS temporary_context (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    content TEXT NOT NULL,
                    source TEXT DEFAULT 'explicit_user',
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL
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
        now = time.time()
        with self._lock, closing(self._connect()) as conn, conn:
            lt = conn.execute("SELECT COUNT(*) FROM long_term").fetchone()[0]
            ep = conn.execute("SELECT COUNT(*) FROM episodic").fetchone()[0]
            promo = conn.execute("SELECT COUNT(*) FROM command_freq WHERE promoted = 1").fetchone()[0]
            tmp = conn.execute("SELECT COUNT(*) FROM temporary_context WHERE expires_at > ?", (now,)).fetchone()[0]
        return {
            "short_term_turns": len(self.short_term),
            "long_term_items": int(lt),
            "episodic_items": int(ep),
            "promoted_reflexes": int(promo),
            "temporary_items": int(tmp),
        }

    # --- Temporary TTL Context (inspired by Leon AI's temporary memory layer) ---
    def add_temporary_context(
        self,
        content: str,
        ttl_seconds: int = 3600,
        source: str = "explicit_user",
    ) -> int:
        """Store a short-lived situational note that automatically expires after ttl_seconds."""
        clean = (content or "").strip()
        if not clean:
            raise ValueError("Temporary context content cannot be empty.")
        if is_sensitive_memory(clean):
            raise ValueError("Sensitive credentials cannot be stored in temporary context.")
        ttl = max(60, min(int(ttl_seconds), 7 * 86400))
        now = time.time()
        expires_at = now + ttl
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute("DELETE FROM temporary_context WHERE expires_at <= ?", (now,))
            cur = conn.execute(
                """
                INSERT INTO temporary_context (content, source, created_at, expires_at)
                VALUES (?, ?, ?, ?)
                """,
                (clean[:500], (source or "explicit_user")[:40], now, expires_at),
            )
            return int(cur.lastrowid)

    def get_temporary_context(self, limit: int = 8) -> List[Dict[str, object]]:
        """Return active (non-expired) temporary context entries, explicit statements first."""
        now = time.time()
        lim = max(1, min(int(limit), 50))
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute("DELETE FROM temporary_context WHERE expires_at <= ?", (now,))
            rows = conn.execute(
                """
                SELECT id, content, source, created_at, expires_at
                FROM temporary_context
                WHERE expires_at > ?
                ORDER BY CASE WHEN source = 'explicit_user' THEN 0 ELSE 1 END, created_at DESC
                LIMIT ?
                """,
                (now, lim),
            ).fetchall()
        return [
            {
                "id": int(r[0]),
                "content": str(r[1]),
                "source": str(r[2]),
                "created_at": float(r[3]),
                "expires_at": float(r[4]),
            }
            for r in rows
            if not is_sensitive_memory(str(r[1]))
        ]

    def build_owner_profile_summary(self, max_items: int = 12) -> str:
        """Build a concise, non-sensitive summary of persistent preferences and active temporary context."""
        prefs = {
            k: v
            for k, v in self.all_preferences().items()
            if not is_sensitive_memory(f"{k}={v}")
        }
        lines: List[str] = []
        if prefs:
            pref_items = "; ".join(f"{k}={v}" for k, v in list(prefs.items())[: max(1, int(max_items))])
            lines.append(f"Preferences: {pref_items}")
        temps = self.get_temporary_context(limit=5)
        if temps:
            temp_items = "; ".join(str(t["content"]) for t in temps)
            lines.append(f"Active temporary context: {temp_items}")
        return "\n".join(lines)

    def recall_context(self, query: str, max_chars: int = 1200) -> Dict[str, object]:
        """Unified character-budgeted recall across preferences, temporary context, and episodes."""
        budget = max(200, int(max_chars))
        q_tokens = _tokenize(query)
        sections: List[str] = []
        used = 0

        temps = self.get_temporary_context(limit=6)
        if temps:
            temp_block = "Temporary context:\n" + "\n".join(f"- {t['content']}" for t in temps)
            if used + len(temp_block) <= budget:
                sections.append(temp_block)
                used += len(temp_block)

        matched_prefs: List[str] = []
        for k, v in self.all_preferences().items():
            if is_sensitive_memory(f"{k}={v}"):
                continue
            if not q_tokens or (q_tokens & _tokenize(f"{k} {v}")):
                matched_prefs.append(f"{k}={v}")
        if matched_prefs:
            pref_block = "Relevant preferences: " + "; ".join(matched_prefs[:8])
            if used + len(pref_block) <= budget:
                sections.append(pref_block)
                used += len(pref_block)

        episodes = self.find_relevant_episodes(query, limit=4)
        ep_lines: List[str] = []
        for ep in episodes:
            status = "OK" if ep.get("success") else "FAIL"
            line = f"- [{status}] {ep.get('command')}"
            if ep.get("correction"):
                line += f" | user_correction: {ep.get('correction')}"
            elif ep.get("fix_note"):
                line += f" | fix: {ep.get('fix_note')}"
            if used + len(line) + 24 <= budget:
                ep_lines.append(line)
                used += len(line) + 1
        if ep_lines:
            sections.append("Relevant episodes:\n" + "\n".join(ep_lines))

        prompt_text = "\n".join(sections)[:budget]
        return {
            "prompt_text": prompt_text,
            "temporary_count": len(temps),
            "preference_count": len(matched_prefs),
            "episode_count": len(ep_lines),
            "chars_used": len(prompt_text),
        }

    def delete_preference(self, key: str) -> bool:
        """Delete a user-approved long-term memory preference by key."""
        with self._lock, closing(self._connect()) as conn, conn:
            cur = conn.execute("DELETE FROM long_term WHERE key = ?", (key.strip().lower(),))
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
        """Remove non-correction episodic entries older than max_age_days and expired temporary context."""
        now = time.time()
        cutoff = now - (max(1, int(max_age_days)) * 86400)
        with self._lock, closing(self._connect()) as conn, conn:
            cur = conn.execute(
                "DELETE FROM episodic WHERE route != 'user_correction' AND created_at < ?",
                (cutoff,),
            )
            deleted = int(cur.rowcount)
            tmp_cur = conn.execute("DELETE FROM temporary_context WHERE expires_at <= ?", (now,))
            deleted_tmp = int(tmp_cur.rowcount)
        return {
            "deleted_episodes": deleted,
            "deleted_temporary": deleted_tmp,
            "max_age_days": max(1, int(max_age_days)),
        }
