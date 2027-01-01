"""Voice-triggered Workflow & Routine Automation Engine for JARVIS.

Supports built-in executive protocols (morning_briefing, work_mode, focus_mode,
status_briefing) and user-defined custom routines stored atomically in
``data/workflows.json``. Every step executes through JARVIS's guarded
``SkillsLoader`` (never arbitrary shell execution) with parallel execution for
read-only steps and strict safety boundaries.
"""
from __future__ import annotations

import concurrent.futures
import json
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.memory import is_sensitive_memory


BUILTIN_WORKFLOWS: Dict[str, Dict[str, object]] = {
    "morning_briefing": {
        "name": "morning_briefing",
        "description": "Executive morning briefing: time, date, system telemetry, and pending to-dos.",
        "parallel": True,
        "steps": [
            {"skill": "system_skill", "action": "get_time", "params": {}},
            {"skill": "system_skill", "action": "get_date", "params": {}},
            {"skill": "system_skill", "action": "system_status", "params": {}},
            {"skill": "productivity_skill", "action": "list_todos", "params": {}},
        ],
    },
    "status_briefing": {
        "name": "status_briefing",
        "description": "Full systems telemetry & pending task report.",
        "parallel": True,
        "steps": [
            {"skill": "system_skill", "action": "system_status", "params": {}},
            {"skill": "timer_skill", "action": "list_timers", "params": {}},
            {"skill": "productivity_skill", "action": "list_todos", "params": {}},
        ],
    },
    "work_mode": {
        "name": "work_mode",
        "description": "Launch VS Code and browser, then report system status and pending to-dos.",
        "parallel": False,
        "steps": [
            {"skill": "system_skill", "action": "open_app", "params": {"app": "vscode"}},
            {"skill": "system_skill", "action": "open_app", "params": {"app": "chrome"}},
            {"skill": "productivity_skill", "action": "list_todos", "params": {}},
        ],
    },
    "focus_mode": {
        "name": "focus_mode",
        "description": "Engage deep focus: mute audio and start a 25-minute focus timer.",
        "parallel": False,
        "steps": [
            {"skill": "system_skill", "action": "set_volume", "params": {"level": 0}},
            {"skill": "timer_skill", "action": "set_timer", "params": {"seconds": 1500, "label": "Deep Focus Session"}},
        ],
    },
}


def _normalize_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (name or "").strip().lower()).strip("_")


class WorkflowEngine:
    """Manage and execute safe, multi-step voice-triggered automation routines."""

    def __init__(self, workflows_path: Path) -> None:
        self.workflows_path = Path(workflows_path)
        self._lock = threading.Lock()
        self._custom: Dict[str, Dict[str, object]] = self._load_custom()

    def _load_custom(self) -> Dict[str, Dict[str, object]]:
        if not self.workflows_path.exists():
            return {}
        try:
            raw = json.loads(self.workflows_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return {str(k): v for k, v in raw.items() if isinstance(v, dict)}
        except (OSError, json.JSONDecodeError):
            pass
        return {}

    def _save_custom(self) -> None:
        try:
            self.workflows_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.workflows_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._custom, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.workflows_path)
        except OSError:
            pass

    def list_workflows(self) -> List[Dict[str, object]]:
        items: List[Dict[str, object]] = []
        for key, wf in BUILTIN_WORKFLOWS.items():
            items.append({
                "name": key,
                "builtin": True,
                "description": wf.get("description", ""),
                "step_count": len(wf.get("steps") or []),
                "parallel": bool(wf.get("parallel", False)),
            })
        with self._lock:
            for key, wf in self._custom.items():
                items.append({
                    "name": key,
                    "builtin": False,
                    "description": wf.get("description", ""),
                    "step_count": len(wf.get("steps") or []),
                    "parallel": bool(wf.get("parallel", False)),
                })
        return items

    def get_workflow(self, name: str) -> Optional[Dict[str, object]]:
        norm = _normalize_name(name)
        if not norm:
            return None
        with self._lock:
            if norm in self._custom:
                return dict(self._custom[norm])
        if norm in BUILTIN_WORKFLOWS:
            return dict(BUILTIN_WORKFLOWS[norm])
        return None

    def save_workflow(
        self,
        name: str,
        steps: List[Dict[str, object]],
        description: str = "",
        parallel: bool = False,
    ) -> Dict[str, object]:
        norm = _normalize_name(name)
        if not norm:
            return {"ok": False, "error": "Invalid workflow name."}
        if not isinstance(steps, list) or not steps:
            return {"ok": False, "error": "Workflow must contain at least one step."}
        clean_steps: List[Dict[str, object]] = []
        for step in steps[:10]:
            if not isinstance(step, dict):
                continue
            skill = str(step.get("skill") or "").strip()
            action = str(step.get("action") or "").strip()
            params = step.get("params") if isinstance(step.get("params"), dict) else {}
            if not skill or not action:
                continue
            serialized = json.dumps({"skill": skill, "action": action, "params": params}, default=str)
            if is_sensitive_memory(serialized) or is_sensitive_memory(description):
                return {"ok": False, "error": "Sensitive credentials cannot be stored in workflows."}
            clean_steps.append({"skill": skill, "action": action, "params": params})
        if not clean_steps:
            return {"ok": False, "error": "No valid skill/action steps provided."}
        with self._lock:
            self._custom[norm] = {
                "name": norm,
                "description": (description or f"Custom routine '{norm}'")[:200],
                "parallel": bool(parallel),
                "steps": clean_steps,
                "updated_at": time.time(),
            }
            self._save_custom()
        return {"ok": True, "name": norm, "step_count": len(clean_steps), "output": f"Saved workflow '{norm}' with {len(clean_steps)} step(s)."}

    def delete_workflow(self, name: str) -> Dict[str, object]:
        norm = _normalize_name(name)
        with self._lock:
            if norm not in self._custom:
                return {"ok": False, "error": f"Custom workflow '{norm}' not found."}
            del self._custom[norm]
            self._save_custom()
        return {"ok": True, "name": norm, "output": f"Deleted custom workflow '{norm}'."}

    def run_workflow(
        self,
        name: str,
        skills_loader: Any,
        context: Optional[Dict[str, object]] = None,
    ) -> Dict[str, object]:
        """Execute a workflow's steps via SkillsLoader (parallel for read-only protocols)."""
        wf = self.get_workflow(name)
        if not wf:
            return {"ok": False, "error": f"Workflow '{name}' not found."}
        steps = list(wf.get("steps") or [])
        if not steps:
            return {"ok": False, "error": f"Workflow '{name}' has no steps."}

        t0 = time.perf_counter()
        results: List[Dict[str, object]] = []

        def _exec_one(step: Dict[str, object]) -> Dict[str, object]:
            skill = str(step.get("skill") or "")
            action = str(step.get("action") or "")
            params = dict(step.get("params") or {}) if isinstance(step.get("params"), dict) else {}
            res = skills_loader.execute(skill, action, params, context=context)
            return {
                "skill": skill,
                "action": action,
                "ok": bool(res.get("ok")),
                "output": str(res.get("output") or res.get("error") or "")[:300],
            }

        if wf.get("parallel") and len(steps) > 1:
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(steps))) as pool:
                futures = [pool.submit(_exec_one, s) for s in steps]
                for fut in futures:
                    try:
                        results.append(fut.result(timeout=15.0))
                    except Exception as exc:
                        results.append({"skill": "", "action": "", "ok": False, "output": str(exc)})
        else:
            for s in steps:
                results.append(_exec_one(s))

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        any_ok = any(r["ok"] for r in results)
        summary_lines = [r["output"] for r in results if r.get("output")]
        spoken = " ".join(summary_lines)[:800] or f"Protocol '{wf['name']}' completed."
        return {
            "ok": any_ok,
            "workflow": wf["name"],
            "elapsed_ms": elapsed_ms,
            "steps": results,
            "output": spoken,
        }
