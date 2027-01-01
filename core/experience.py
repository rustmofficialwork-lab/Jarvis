"""Procedural Experience Manager for JARVIS (inspired by Leon AI's ExperienceManager).

Records verified multi-step workflows into SQLite and readable Markdown files
under ``data/experiences/`` with bounded retention, separate load/use counters,
sensitive-data filtering, and zero-LLM local lexical matching.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Dict, List, Optional

from core.db import open_db
from core.memory import is_sensitive_memory


def _tokenize(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-zA-Z0-9\u0900-\u097F]+", (text or "").lower()) if len(w) > 1}


def _slugify(text: str, max_len: int = 48) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return (slug[:max_len].strip("-") or "procedure")


class ExperienceManager:
    """Manage bounded, verified procedural experiences in SQLite + Markdown."""

    def __init__(
        self,
        db_path: Path,
        experiences_dir: Optional[Path] = None,
        max_experiences: int = 100,
    ) -> None:
        self.db_path = Path(db_path)
        self.experiences_dir = Path(experiences_dir) if experiences_dir else (self.db_path.parent / "experiences")
        self.max_experiences = max(10, int(max_experiences))
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        return open_db(self.db_path, timeout=5.0)

    def _init_db(self) -> None:
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS procedural_experiences (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL,
                    steps_json TEXT NOT NULL,
                    skills_json TEXT NOT NULL,
                    revision INTEGER NOT NULL DEFAULT 1,
                    load_count INTEGER NOT NULL DEFAULT 0,
                    use_count INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    last_loaded_at REAL,
                    last_used_at REAL
                )
                """
            )

    def _write_markdown(
        self,
        exp_id: str,
        name: str,
        description: str,
        steps: List[Dict[str, object]],
        skills: List[str],
    ) -> None:
        try:
            self.experiences_dir.mkdir(parents=True, exist_ok=True)
            md_path = self.experiences_dir / f"{exp_id}.md"
            lines = [
                f"# {name}",
                "",
                f"- **ID:** `{exp_id}`",
                f"- **Skills:** {', '.join(skills) if skills else 'general'}",
                f"- **Description:** {description}",
                "",
                "## Verified Steps",
            ]
            for idx, step in enumerate(steps, start=1):
                desc = str(step.get("description") or "").strip()
                skill = str(step.get("skill") or "").strip()
                action = str(step.get("action") or "").strip()
                tag = f" (`{skill}.{action}`)" if skill and action else ""
                lines.append(f"{idx}. {desc}{tag}")
            tmp = md_path.with_suffix(".md.tmp")
            tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
            tmp.replace(md_path)
        except OSError:
            pass

    def _remove_markdown(self, exp_id: str) -> None:
        try:
            (self.experiences_dir / f"{exp_id}.md").unlink(missing_ok=True)
        except OSError:
            pass

    def record_experience(
        self,
        goal: str,
        steps: List[Dict[str, object]],
        *,
        name: Optional[str] = None,
    ) -> Optional[str]:
        """Record or update a verified multi-step workflow. Returns experience ID or None."""
        clean_goal = (goal or "").strip()
        if not clean_goal or len(steps) < 2:
            return None

        # Only persist verified successful steps and reject any sensitive data.
        clean_steps: List[Dict[str, object]] = []
        skills_used: List[str] = []
        for raw in steps[:8]:
            if not isinstance(raw, dict):
                continue
            if raw.get("ok") is False:
                continue
            desc = str(raw.get("description") or "").strip()[:240]
            skill = str(raw.get("skill") or "").strip()[:80]
            action = str(raw.get("action") or "").strip()[:80]
            if not desc:
                continue
            if any(is_sensitive_memory(v) for v in (clean_goal, desc, skill, action)):
                return None
            clean_steps.append({"description": desc, "skill": skill, "action": action})
            if skill and skill not in skills_used:
                skills_used.append(skill)

        if len(clean_steps) < 2:
            return None

        exp_name = (name or clean_goal[:64]).strip()
        if is_sensitive_memory(exp_name):
            return None

        norm_key = " ".join(sorted(_tokenize(clean_goal))) or clean_goal.lower()
        digest = hashlib.sha256(norm_key.encode("utf-8")).hexdigest()[:10]
        exp_id = f"{_slugify(exp_name, 28)}-{digest}"
        now = time.time()
        steps_json = json.dumps(clean_steps, ensure_ascii=False)
        skills_json = json.dumps(skills_used, ensure_ascii=False)

        with self._lock, closing(self._connect()) as conn, conn:
            existing = conn.execute(
                "SELECT revision FROM procedural_experiences WHERE id = ?",
                (exp_id,),
            ).fetchone()
            if existing:
                rev = int(existing[0]) + 1
                conn.execute(
                    """
                    UPDATE procedural_experiences
                    SET name = ?, description = ?, steps_json = ?, skills_json = ?,
                        revision = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (exp_name, clean_goal[:240], steps_json, skills_json, rev, now, exp_id),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO procedural_experiences (
                        id, name, description, steps_json, skills_json,
                        revision, load_count, use_count, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, 1, 0, 0, ?, ?)
                    """,
                    (exp_id, exp_name, clean_goal[:240], steps_json, skills_json, now, now),
                )
            evicted = self._enforce_retention_locked(conn)

        for old_id in evicted:
            self._remove_markdown(old_id)
        self._write_markdown(exp_id, exp_name, clean_goal[:240], clean_steps, skills_used)
        return exp_id

    def _enforce_retention_locked(self, conn: sqlite3.Connection) -> List[str]:
        rows = conn.execute(
            """
            SELECT id FROM procedural_experiences
            ORDER BY COALESCE(last_used_at, created_at) DESC, updated_at DESC
            """
        ).fetchall()
        if len(rows) <= self.max_experiences:
            return []
        to_delete = [str(r[0]) for r in rows[self.max_experiences :]]
        for old_id in to_delete:
            conn.execute("DELETE FROM procedural_experiences WHERE id = ?", (old_id,))
        return to_delete

    def find_relevant(self, query: str, limit: int = 3) -> List[Dict[str, object]]:
        """Local lexical shortlist matching without any LLM call."""
        q_tokens = _tokenize(query)
        if not q_tokens:
            return []
        lim = max(1, min(int(limit), 10))
        with self._lock, closing(self._connect()) as conn, conn:
            rows = conn.execute(
                """
                SELECT id, name, description, steps_json, skills_json,
                       revision, load_count, use_count, created_at, updated_at
                FROM procedural_experiences
                ORDER BY COALESCE(last_used_at, updated_at) DESC
                LIMIT 200
                """
            ).fetchall()

        scored: List[tuple[float, Dict[str, object]]] = []
        for row in rows:
            exp_id, name, desc, steps_json, skills_json, rev, loads, uses, created, updated = row
            try:
                steps = json.loads(steps_json)
                skills = json.loads(skills_json)
            except (json.JSONDecodeError, TypeError):
                continue
            hay_parts = [str(name), str(desc), " ".join(str(s) for s in skills)]
            hay_parts.extend(str(st.get("description") or "") for st in steps if isinstance(st, dict))
            h_tokens = _tokenize(" ".join(hay_parts))
            overlap = len(q_tokens & h_tokens)
            if overlap <= 0:
                continue
            score = (overlap / max(1, len(q_tokens))) + min(0.25, int(uses) * 0.03)
            scored.append(
                (
                    score,
                    {
                        "id": str(exp_id),
                        "name": str(name),
                        "description": str(desc),
                        "steps": steps,
                        "skills": skills,
                        "revision": int(rev),
                        "load_count": int(loads),
                        "use_count": int(uses),
                        "score": round(score, 3),
                        "created_at": float(created),
                        "updated_at": float(updated),
                    },
                )
            )

        scored.sort(key=lambda item: item[0], reverse=True)
        selected = [item for _, item in scored[:lim]]
        if selected:
            now = time.time()
            with self._lock, closing(self._connect()) as conn, conn:
                for item in selected:
                    conn.execute(
                        """
                        UPDATE procedural_experiences
                        SET load_count = load_count + 1, last_loaded_at = ?
                        WHERE id = ?
                        """,
                        (now, item["id"]),
                    )
                    item["load_count"] = int(item["load_count"]) + 1
        return selected

    def mark_used(self, exp_id: str) -> bool:
        """Increment use_count when a loaded experience contributes to a verified run."""
        now = time.time()
        with self._lock, closing(self._connect()) as conn, conn:
            cur = conn.execute(
                """
                UPDATE procedural_experiences
                SET use_count = use_count + 1, last_used_at = ?
                WHERE id = ?
                """,
                (now, str(exp_id)),
            )
            return cur.rowcount > 0

    def list_experiences(self, limit: int = 20) -> List[Dict[str, object]]:
        lim = max(1, min(int(limit), 200))
        with self._lock, closing(self._connect()) as conn, conn:
            rows = conn.execute(
                """
                SELECT id, name, description, skills_json, revision, load_count, use_count, updated_at
                FROM procedural_experiences
                ORDER BY COALESCE(last_used_at, updated_at) DESC
                LIMIT ?
                """,
                (lim,),
            ).fetchall()
        out: List[Dict[str, object]] = []
        for r in rows:
            try:
                skills = json.loads(r[3])
            except (json.JSONDecodeError, TypeError):
                skills = []
            out.append(
                {
                    "id": str(r[0]),
                    "name": str(r[1]),
                    "description": str(r[2]),
                    "skills": skills,
                    "revision": int(r[4]),
                    "load_count": int(r[5]),
                    "use_count": int(r[6]),
                    "updated_at": float(r[7]),
                }
            )
        return out

    def delete_experience(self, exp_id: str) -> bool:
        with self._lock, closing(self._connect()) as conn, conn:
            cur = conn.execute("DELETE FROM procedural_experiences WHERE id = ?", (str(exp_id),))
            deleted = cur.rowcount > 0
        if deleted:
            self._remove_markdown(str(exp_id))
        return deleted

    def stats(self) -> Dict[str, int]:
        with self._lock, closing(self._connect()) as conn, conn:
            total = conn.execute("SELECT COUNT(*) FROM procedural_experiences").fetchone()[0]
            used = conn.execute("SELECT COALESCE(SUM(use_count), 0) FROM procedural_experiences").fetchone()[0]
        return {"total_experiences": int(total), "total_reuses": int(used)}
