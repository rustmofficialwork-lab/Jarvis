"""Skill adapter for running and managing voice-triggered automation workflows."""
from __future__ import annotations

from pathlib import Path
from typing import Dict, Optional

from core.workflows import WorkflowEngine

SKILL_DESCRIPTION = "Run built-in or custom automation protocols (morning_briefing, work_mode, focus_mode, status_briefing)."
SKILL_ACTIONS = ["run_protocol", "list_protocols"]


def _get_engine(context: Optional[Dict[str, object]] = None) -> WorkflowEngine:
    if isinstance(context, dict):
        wf = context.get("workflows")
        if isinstance(wf, WorkflowEngine):
            return wf
        cfg = context.get("config")
        if cfg is not None and hasattr(cfg, "data_dir"):
            return WorkflowEngine(Path(cfg.data_dir) / "workflows.json")
    return WorkflowEngine(Path("data") / "workflows.json")


def run_protocol(name: str, context: Optional[Dict[str, object]] = None) -> Dict[str, object]:
    """Run a named automation protocol through the guarded SkillsLoader."""
    if not isinstance(context, dict) or context.get("skills") is None:
        return {"ok": False, "error": "Skills runtime not available in context."}
    engine = _get_engine(context)
    return engine.run_workflow(name, context["skills"], context=context)


def list_protocols(context: Optional[Dict[str, object]] = None) -> Dict[str, object]:
    """List available built-in and custom automation protocols."""
    engine = _get_engine(context)
    items = engine.list_workflows()
    lines = [f"- {it['name']}: {it['description']} ({it['step_count']} steps)" for it in items]
    return {"ok": True, "protocols": items, "output": "\n".join(lines)}
