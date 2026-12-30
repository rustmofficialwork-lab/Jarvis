"""Unified SQLite database helper for JARVIS (WAL mode, single data/jarvis.db)."""
from __future__ import annotations

import sqlite3
from pathlib import Path


def open_db(db_path: Path, timeout: float = 5.0) -> sqlite3.Connection:
    """Open a SQLite database connection with WAL mode and sane concurrency defaults."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=timeout)
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
    except sqlite3.Error:
        pass
    return conn
