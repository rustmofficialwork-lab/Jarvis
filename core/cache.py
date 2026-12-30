"""Persistent SQLite prompt & context cache to cut latency and API costs."""
from __future__ import annotations

from contextlib import closing
import hashlib
import sqlite3
import threading
import time
from pathlib import Path
from typing import Dict, Optional


class PromptCache:
    """Thread-safe SQLite response cache with TTL and hit/miss metrics."""

    def __init__(self, db_path: Path, default_ttl_sec: int = 3600 * 6):
        """Prepare the SQLite cache database and initialize session hit/miss counters."""
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.default_ttl_sec = default_ttl_sec
        self._lock = threading.Lock()
        self._hits = 0
        self._misses = 0
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        """Open a SQLite connection with WAL mode and bounded lock wait."""
        from core.db import open_db
        return open_db(self.db_path, timeout=5.0)

    def _init_db(self) -> None:
        """Create the cache table when it does not already exist."""
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS cache (
                    key TEXT PRIMARY KEY,
                    provider TEXT,
                    response TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    hits INTEGER DEFAULT 0
                )
                """
            )

    @staticmethod
    def make_key(prompt: str, system: str = "", tier: str = "fast") -> str:
        """Create a stable SHA-256 key from normalized prompt, system text, and model tier."""
        norm = f"{tier}||{' '.join(system.lower().split())}||{' '.join(prompt.lower().split())}"
        return hashlib.sha256(norm.encode("utf-8")).hexdigest()

    def get(self, key: str) -> Optional[str]:
        """Return a non-expired cached response and update hit/miss metrics."""
        now = time.time()
        with self._lock, closing(self._connect()) as conn, conn:
            row = conn.execute(
                "SELECT response, expires_at FROM cache WHERE key = ?",
                (key,),
            ).fetchone()
            if not row:
                self._misses += 1
                return None
            response, expires_at = row
            if expires_at < now:
                conn.execute("DELETE FROM cache WHERE key = ?", (key,))
                self._misses += 1
                return None
            conn.execute("UPDATE cache SET hits = hits + 1 WHERE key = ?", (key,))
            self._hits += 1
            return response

    def set(self, key: str, response: str, provider: str = "unknown", ttl_sec: Optional[int] = None) -> None:
        """Insert or replace a response with the configured or supplied TTL."""
        now = time.time()
        ttl = self.default_ttl_sec if ttl_sec is None else max(1, ttl_sec)
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO cache (key, provider, response, created_at, expires_at, hits)
                VALUES (?, ?, ?, ?, ?, 0)
                """,
                (key, provider, response, now, now + ttl),
            )

    def clear_expired(self) -> int:
        """Delete expired cache rows and return the number removed."""
        with self._lock, closing(self._connect()) as conn, conn:
            cur = conn.execute("DELETE FROM cache WHERE expires_at < ?", (time.time(),))
            return cur.rowcount

    def stats(self) -> Dict[str, object]:
        """Return entry count and cache hit/miss statistics."""
        with self._lock, closing(self._connect()) as conn, conn:
            total = conn.execute("SELECT COUNT(*) FROM cache").fetchone()[0]
            saved_hits = conn.execute("SELECT COALESCE(SUM(hits), 0) FROM cache").fetchone()[0]
        return {
            "entries": int(total),
            "session_hits": self._hits,
            "session_misses": self._misses,
            "total_saved_calls": int(saved_hits),
        }
