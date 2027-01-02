"""Screen vision analysis skill."""
from __future__ import annotations

from typing import Dict, Optional

from core.vision import analyze_screen as _analyze_screen

SKILL_DESCRIPTION = "Capture, analyze, and visually click elements on screen using offline OCR & multimodal AI."
SKILL_ACTIONS = ["analyze_screen", "vision_click"]


def analyze_screen(prompt: str = "Describe what is visible on screen.", context: Optional[Dict[str, object]] = None) -> Dict[str, object]:
    if not context or not context.get("llm"):
        return {"ok": False, "error": "LLM router not available"}
    res = _analyze_screen(context["llm"], prompt)
    if res.get("ok"):
        res["output"] = str(res.get("analysis", ""))
    return res


def vision_click(target: str = "", context: Optional[Dict[str, object]] = None) -> Dict[str, object]:
    """Locate any visible text or button on screen via offline Windows OCR / Vision Grid and click it."""
    from core.vision_click import vision_click_target
    llm = context.get("llm") if isinstance(context, dict) else None
    return vision_click_target(target, llm=llm)
