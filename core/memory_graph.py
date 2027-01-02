"""Personal Memory Graph for JARVIS (SQLite-backed entities & relations).

Automatically remembers the user's recent projects, files, favorite apps, topics,
and habits (excluding sensitive secrets) so JARVIS knows context like
"kal jis file par kaam kar rahe the" or "mera project kholo".
"""
from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional

from core.memory import is_sensitive_memory


class PersonalMemoryGraph:
    """Lightweight persistent knowledge graph stored inside JARVIS's SQLite DB."""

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
                CREATE TABLE IF NOT EXISTS memory_entities (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL,
                    name TEXT NOT NULL,
                    meta TEXT NOT NULL DEFAULT '',
                    use_count INTEGER NOT NULL DEFAULT 1,
                    last_used REAL NOT NULL,
                    UNIQUE(kind, name)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS memory_relations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    subject TEXT NOT NULL,
                    predicate TEXT NOT NULL,
                    obj TEXT NOT NULL,
                    updated_at REAL NOT NULL,
                    UNIQUE(subject, predicate, obj)
                )
                """
            )
            conn.commit()

    def record_entity(
        self,
        kind: str,
        name: str,
        meta: str = "",
        *,
        metadata: Optional[Dict[str, object]] = None,
    ) -> bool:
        """Record or bump a personal entity (file, project, app, topic, contact)."""
        k = (kind or "").strip().lower()[:32]
        n = (name or "").strip()[:240]
        if not meta and isinstance(metadata, dict) and metadata:
            import json
            meta = json.dumps(metadata, ensure_ascii=False)
        m = (meta or "").strip()[:400]
        if not k or not n or is_sensitive_memory(f"{n} {m}"):
            return False
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO memory_entities (kind, name, meta, use_count, last_used)
                VALUES (?, ?, ?, 1, ?)
                ON CONFLICT(kind, name) DO UPDATE SET
                    meta = CASE WHEN excluded.meta != '' THEN excluded.meta ELSE memory_entities.meta END,
                    use_count = memory_entities.use_count + 1,
                    last_used = excluded.last_used
                """,
                (k, n, m, now),
            )
            conn.commit()
        return True

    def record_relation(self, subject: str, predicate: str, obj: str) -> bool:
        """Store a typed personal fact triple (e.g. user -> works_on -> Jarvis)."""
        s = (subject or "").strip()[:120]
        p = (predicate or "").strip().lower()[:64]
        o = (obj or "").strip()[:240]
        if not s or not p or not o or is_sensitive_memory(f"{s} {p} {o}"):
            return False
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO memory_relations (subject, predicate, obj, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(subject, predicate, obj) DO UPDATE SET updated_at = excluded.updated_at
                """,
                (s, p, o, now),
            )
            conn.commit()
        return True

    def recent_entities(self, kind: Optional[str] = None, limit: int = 8) -> List[Dict[str, object]]:
        lim = max(1, min(30, int(limit)))
        with self._lock, self._connect() as conn:
            if kind:
                rows = conn.execute(
                    "SELECT kind, name, meta, use_count, last_used FROM memory_entities WHERE kind = ? ORDER BY last_used DESC LIMIT ?",
                    (kind.strip().lower(), lim),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT kind, name, meta, use_count, last_used FROM memory_entities ORDER BY last_used DESC LIMIT ?",
                    (lim,),
                ).fetchall()
        return [
            {
                "kind": str(r["kind"]),
                "name": str(r["name"]),
                "meta": str(r["meta"]),
                "use_count": int(r["use_count"]),
                "last_used": float(r["last_used"]),
            }
            for r in rows
        ]

    def get_latest_by_kind(self, kind: str) -> Optional[Dict[str, object]]:
        items = self.recent_entities(kind=kind, limit=1)
        return items[0] if items else None

    def format_context_summary(self, limit: int = 8) -> str:
        """Build a compact personal context snippet for JARVIS Brain prompts."""
        entities = self.recent_entities(limit=limit)
        with self._lock, self._connect() as conn:
            rels = conn.execute(
                "SELECT subject, predicate, obj FROM memory_relations ORDER BY updated_at DESC LIMIT 6"
            ).fetchall()
        parts: List[str] = []
        if entities:
            ent_strs = [
                f"{e['kind']}:{e['name']}" + (f" ({e['meta'][:60]})" if e["meta"] else "")
                for e in entities[:6]
            ]
            parts.append("Recent personal activity: " + ", ".join(ent_strs))
        if rels:
            rel_strs = [f"{r['subject']} {r['predicate']} {r['obj']}" for r in rels]
            parts.append("Known personal facts: " + "; ".join(rel_strs))
        return "\n".join(parts)
