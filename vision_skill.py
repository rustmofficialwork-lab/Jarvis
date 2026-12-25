"""Screen vision analysis skill."""
from __future__ import annotations

from typing import Dict, Optional

from core.vision import analyze_screen as _analyze_screen

SKILL_DESCRIPTION = "Capture and analyze current screen content/errors using multimodal AI."
SKILL_ACTIONS = ["analyze_screen"]


def analyze_screen(prompt: str = "Describe what is visible on screen.", context: Optional[Dict[str, object]] = None) -> Dict[str, object]:
    if not context or not context.get("llm"):
        return {"ok": False, "error": "LLM router not available"}
    res = _analyze_screen(context["llm"], prompt)
    if res.get("ok"):
        res["output"] = str(res.get("analysis", ""))
    return res
