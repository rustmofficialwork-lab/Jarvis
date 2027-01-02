"""Workspace & Daily Protocol Skill: Morning Protocol, Background Research-to-File, Git Summary & Recent Recall."""
from __future__ import annotations

import os
import re
import sqlite3
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

SKILL_DESCRIPTION = (
    "Morning protocol briefing, background research-to-file missions, "
    "Git workspace summary, recent project recall, and background mission status."
)
SKILL_ACTIONS = [
    "morning_protocol",
    "research_to_file",
    "git_workspace_summary",
    "open_recent_project",
    "list_background_missions",
]


def _no_window_kwargs() -> Dict[str, Any]:
    if sys.platform == "win32":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


def _safe_slug(text: str, max_len: int = 36) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", (text or "").strip().lower()).strip("_")
    return (slug[:max_len] or "research").strip("_")


def _pending_todos(db_path: Path, limit: int = 5) -> List[str]:
    if not db_path.exists():
        return []
    try:
        with sqlite3.connect(str(db_path), timeout=3.0) as conn:
            tbl = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='todos'"
            ).fetchone()
            if not tbl:
                return []
            rows = conn.execute(
                "SELECT task FROM todos WHERE done = 0 ORDER BY id ASC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
            return [str(r[0]) for r in rows if r and r[0]]
    except Exception:
        return []


def morning_protocol(context: Optional[Dict[str, Any]] = None) -> Dict[str, object]:
    """Build a real-time Iron-Man style daily briefing from clock, todos, alarms, memory graph, and workers."""
    ctx = context or {}
    cfg = ctx.get("config")
    memory = ctx.get("memory")
    scheduler = ctx.get("scheduler")
    memory_graph = ctx.get("memory_graph")
    workers = ctx.get("workers")

    now = datetime.now()
    hour = now.hour
    greet = "Good morning" if 4 <= hour < 12 else ("Good afternoon" if 12 <= hour < 17 else "Good evening")
    user_name = ""
    city = ""
    if memory is not None and hasattr(memory, "get_preference"):
        try:
            user_name = str(memory.get_preference("user_name") or "").strip()
            city = str(memory.get_preference("city") or "").strip()
        except Exception:
            pass
    title = user_name or (getattr(cfg, "user_title", "Boss") if cfg else "Boss")

    parts = [
        f"{greet} {title}! Abhi {now.strftime('%I:%M %p').lstrip('0')} baj rahe hain, {now.strftime('%A, %d %B %Y')}."
    ]

    # Pending To-Dos
    todos: List[str] = []
    if cfg is not None and hasattr(cfg, "data_dir"):
        todos = _pending_todos(Path(cfg.data_dir) / "jarvis.db", limit=4)
    if todos:
        parts.append(f"Aapke {len(todos)} pending tasks hain: " + "; ".join(todos[:3]) + ".")
    else:
        parts.append("Abhi koi pending to-do task nahi hai.")

    # Active scheduled alarms / missions
    active_missions = []
    if scheduler is not None and hasattr(scheduler, "list_missions"):
        try:
            active_missions = [
                m for m in (scheduler.list_missions() or [])
                if str(m.get("status", "")).lower() in {"pending", "ringing", "scheduled", "active"}
            ]
        except Exception:
            active_missions = []
    if active_missions:
        parts.append(f"{len(active_missions)} active alarm/mission scheduled hai.")

    # Recent files / projects from Personal Memory Graph
    if memory_graph is not None and hasattr(memory_graph, "recent_entities"):
        try:
            recent = memory_graph.recent_entities(limit=3)
            if recent:
                names = [f"{r['name']} ({r['kind']})" for r in recent]
                parts.append("Recent workspace activity: " + ", ".join(names) + ".")
        except Exception:
            pass

    # Running background workers
    if workers is not None and hasattr(workers, "list_jobs"):
        try:
            running = [j for j in workers.list_jobs(limit=5) if j.get("status") in {"queued", "running"}]
            if running:
                parts.append(f"{len(running)} background mission abhi chal raha hai.")
        except Exception:
            pass

    # Optional saved-city weather (best-effort)
    if city:
        try:
            from skills.web_skill import get_weather
            w = get_weather(city=city)
            if w.get("ok") and w.get("output"):
                parts.append(str(w["output"]))
        except Exception:
            pass

    return {
        "ok": True,
        "output": " ".join(parts),
        "pending_todos": len(todos),
        "active_missions": len(active_missions),
    }


def research_to_file(
    topic: str,
    background: bool = True,
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, object]:
    """Research a topic using web search + AI synthesis and write a clean Markdown report to disk."""
    clean_topic = (topic or "").strip()
    if not clean_topic:
        return {"ok": False, "error": "Research ke liye koi topic bataiye, Boss."}

    ctx = context or {}
    cfg = ctx.get("config")
    llm = ctx.get("llm")
    workers = ctx.get("workers")
    memory_graph = ctx.get("memory_graph")

    reports_dir = (
        Path(cfg.workspace_dir) / "reports"
        if cfg is not None and hasattr(cfg, "workspace_dir")
        else Path.cwd() / "workspace" / "reports"
    )

    def _run_research() -> Dict[str, object]:
        reports_dir.mkdir(parents=True, exist_ok=True)
        web_items: List[Dict[str, str]] = []
        web_raw = ""
        try:
            from skills.web_skill import search_web
            res = search_web(clean_topic, max_results=5)
            if res.get("ok"):
                web_raw = str(res.get("output") or "")
                raw_list = res.get("results")
                if isinstance(raw_list, list):
                    for item in raw_list[:5]:
                        if isinstance(item, dict):
                            web_items.append({
                                "title": str(item.get("title") or "").strip(),
                                "snippet": str(item.get("snippet") or item.get("body") or "").strip(),
                                "url": str(item.get("url") or item.get("href") or "").strip(),
                            })
        except Exception:
            pass

        evidence_lines = [
            f"- {it['title']}: {it['snippet']}" + (f" ({it['url']})" if it["url"] else "")
            for it in web_items
            if it.get("title") or it.get("snippet")
        ]
        evidence = "\n".join(evidence_lines) or web_raw[:2500] or "No live web results available (offline mode)."

        report_body = ""
        if llm is not None and hasattr(llm, "generate"):
            try:
                resp = llm.generate(
                    f"Write a concise, clear, accurate Markdown research brief on: {clean_topic}\n\n"
                    f"Live evidence:\n{evidence}\n\n"
                    "Structure with: # Title, ## Key Takeaways (bullets), ## Summary, and ## Next Actions.",
                    system="You are JARVIS Research Analyst. Produce clean, factual, human-friendly Markdown reports.",
                    tier="fast",
                    task_type="research",
                )
                if getattr(resp, "provider", "offline") != "offline" and len(str(resp.text or "").strip()) >= 40:
                    report_body = str(resp.text).strip()
            except Exception:
                pass

        if not report_body:
            bullet_block = "\n".join(evidence_lines) if evidence_lines else "- Live web search was unavailable; topic recorded for follow-up."
            report_body = (
                f"# Research Report: {clean_topic}\n\n"
                f"_Generated by JARVIS on {datetime.now().strftime('%Y-%m-%d %H:%M')}_\n\n"
                f"## Key Findings\n{bullet_block}\n"
            )

        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"JARVIS_Research_{_safe_slug(clean_topic)}_{ts}.md"
        out_path = reports_dir / filename
        out_path.write_text(report_body, encoding="utf-8")

        if memory_graph is not None and hasattr(memory_graph, "record_entity"):
            try:
                memory_graph.record_entity("file", str(out_path), metadata={"topic": clean_topic})
                memory_graph.record_entity("topic", clean_topic, metadata={"report": str(out_path)})
                memory_graph.record_relation(clean_topic, "generated_report", str(out_path))
            except Exception:
                pass

        return {
            "ok": True,
            "path": str(out_path),
            "filename": filename,
            "output": f"Boss, '{clean_topic}' par research complete ho gayi aur report {filename} me save kar di hai.",
        }

    if background and workers is not None and hasattr(workers, "submit"):
        job = workers.submit(f"Research: {clean_topic[:50]}", _run_research)
        jid = job["id"] if isinstance(job, dict) else getattr(job, "job_id", "")
        return {
            "ok": True,
            "background": True,
            "job_id": jid,
            "output": (
                f"Theek hai Boss, '{clean_topic}' par background me research shuru kar di hai "
                f"(Mission #{jid}). Complete hote hi aapko bata dunga."
            ),
        }

    return _run_research()


def git_workspace_summary(
    path: str = "",
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, object]:
    """Return a clean branch, dirty-file count, and recent commits summary for a Git repository."""
    ctx = context or {}
    cfg = ctx.get("config")
    target = Path(path).expanduser() if (path or "").strip() else (
        Path(cfg.base_dir) if cfg is not None and hasattr(cfg, "base_dir") else Path.cwd()
    )
    if not target.exists():
        return {"ok": False, "error": f"Folder nahi mila: {target}"}

    try:
        st = subprocess.run(
            ["git", "status", "-sb"],
            cwd=str(target),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
            **_no_window_kwargs(),
        )
        if st.returncode != 0:
            return {"ok": False, "error": f"{target.name} ek Git repository nahi hai."}
        lines = [ln for ln in (st.stdout or "").splitlines() if ln.strip()]
        branch_line = lines[0].lstrip("# ").strip() if lines else "unknown"
        changed = max(0, len(lines) - 1)

        lg = subprocess.run(
            ["git", "log", "-n", "3", "--oneline"],
            cwd=str(target),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
            **_no_window_kwargs(),
        )
        commits = [ln.strip() for ln in (lg.stdout or "").splitlines() if ln.strip()]
        summary = f"Repo {target.name} ({branch_line}) me {changed} uncommitted change(s) hain."
        if commits:
            summary += " Latest commits: " + " | ".join(commits[:3])
        return {
            "ok": True,
            "branch": branch_line,
            "changed_files": changed,
            "commits": commits,
            "output": summary,
        }
    except Exception as exc:
        return {"ok": False, "error": f"Git summary check fail hua: {exc}"}


def open_recent_project(context: Optional[Dict[str, Any]] = None) -> Dict[str, object]:
    """Recall and open the most recently accessed file or project from PersonalMemoryGraph."""
    ctx = context or {}
    cfg = ctx.get("config")
    memory_graph = ctx.get("memory_graph")

    candidate_path: Optional[Path] = None
    if memory_graph is not None and hasattr(memory_graph, "get_latest_by_kind"):
        for kind in ("file", "project"):
            rec = memory_graph.get_latest_by_kind(kind)
            if rec and rec.get("name"):
                p = Path(str(rec["name"]))
                if p.exists():
                    candidate_path = p
                    break

    if candidate_path is None and cfg is not None and hasattr(cfg, "workspace_dir"):
        ws = Path(cfg.workspace_dir)
        if ws.exists():
            files = [p for p in ws.rglob("*") if p.is_file()]
            if files:
                candidate_path = max(files, key=lambda p: p.stat().st_mtime)

    if candidate_path is None:
        return {"ok": False, "error": "Abhi koi recent file ya project memory me saved nahi hai, Boss."}

    if sys.platform == "win32" and hasattr(os, "startfile"):
        try:
            os.startfile(str(candidate_path))  # type: ignore[attr-defined]
        except Exception:
            pass

    return {
        "ok": True,
        "path": str(candidate_path),
        "output": f"Boss, aapki recent file mil gayi: {candidate_path.name} ({candidate_path}).",
    }


def list_background_missions(context: Optional[Dict[str, Any]] = None) -> Dict[str, object]:
    """List currently running and recent background autonomous worker jobs."""
    ctx = context or {}
    workers = ctx.get("workers")
    if workers is None or not hasattr(workers, "list_jobs"):
        return {"ok": True, "jobs": [], "output": "Abhi koi background mission active nahi hai, Boss."}
    jobs = workers.list_jobs(limit=10)
    if not jobs:
        return {"ok": True, "jobs": [], "output": "Abhi koi background mission run nahi hua hai, Boss."}
    lines = [f"- [{str(j.get('status', '')).upper()}] {j.get('title', 'Mission')} (#{j.get('id', j.get('job_id', ''))})" for j in jobs[:5]]
    return {
        "ok": True,
        "jobs": jobs,
        "output": "Background missions:\n" + "\n".join(lines),
    }


def execute(action: str, params: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, object]:
    act = (action or "").strip().lower()
    prm = params or {}
    if act == "morning_protocol":
        return morning_protocol(context=context)
    if act == "research_to_file":
        return research_to_file(
            topic=str(prm.get("topic") or prm.get("query") or ""),
            background=bool(prm.get("background", True)),
            context=context,
        )
    if act == "git_workspace_summary":
        return git_workspace_summary(path=str(prm.get("path") or ""), context=context)
    if act == "open_recent_project":
        return open_recent_project(context=context)
    if act == "list_background_missions":
        return list_background_missions(context=context)
    return {"ok": False, "error": f"Unknown workspace_skill action: {act}"}
