"""Autonomous Observe -> Think -> Act -> Verify Agent Loop for JARVIS.

Enables multi-step real desktop & tool automation:
1. Observe active window, UI elements (UIA), and previous action outcomes.
2. Think via JARVIS LLM to pick the next concrete step (or mark goal done).
3. Safety-check every step via core.safety.classify_command.
4. Act via UI Automation, desktop automation, or registered skills.
5. Verify outcome and self-correct if a step fails (bounded to max_steps).
"""
from __future__ import annotations

import json
import re
import time
from typing import Any, Callable, Dict, List, Optional

from core.safety import classify_command
from core.ui_automation import (
    click_ui_element,
    format_ui_summary,
    inspect_active_window_ui,
    type_into_ui_element,
)


_SENSITIVE_STEP_RE = re.compile(
    r"\b(?:send|bhej|bhejo|submit|delete|del|remove|erase|wipe|pay|payment|checkout|"
    r"purchase|buy|transfer|order|shutdown|restart|reboot|format|uninstall|close\s+all|"
    r"alt\+f4|confirm\s+order|place\s+order|post\s+now|publish)\b",
    re.IGNORECASE,
)


class AutonomousAgentLoop:
    """Bounded Observe-Think-Act-Verify executor for multi-step real computer tasks."""

    def __init__(self, max_steps: int = 6):
        self.max_steps = max(1, min(10, int(max_steps)))

    @staticmethod
    def _parse_plan_json(raw: str) -> Optional[Dict[str, Any]]:
        text = (raw or "").strip()
        if not text:
            return None
        if "```" in text:
            m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
            if m:
                text = m.group(1).strip()
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end <= start:
            return None
        try:
            obj = json.loads(text[start : end + 1])
            return obj if isinstance(obj, dict) else None
        except (json.JSONDecodeError, ValueError, TypeError):
            return None

    @staticmethod
    def is_sensitive_step(action: str, params: Dict[str, Any]) -> bool:
        """Return True if an autonomous step could send messages, delete data, pay, or close apps."""
        act = (action or "").strip().lower()
        joined = " ".join(str(v) for v in (params or {}).values() if v is not None)
        if act == "hotkey" and "alt+f4" in joined.lower():
            return True
        if act == "ui_type" and bool((params or {}).get("submit", False)):
            if re.search(r"\b(?:message|chat|mail|email|whatsapp|reply|send|comment|post|pay)\b", joined, re.IGNORECASE):
                return True
        if act == "skill":
            sk_act = str((params or {}).get("action") or "").lower()
            if re.search(r"(?:delete|remove|shutdown|restart|send|kill|close|format)", sk_act):
                return True
        return bool(_SENSITIVE_STEP_RE.search(f"{act} {joined}"))

    @staticmethod
    def _can_use_vision(runtime: Any) -> bool:
        if getattr(runtime, "headless", False):
            return False
        llm = getattr(runtime, "llm", None)
        cfg = getattr(llm, "config", None)
        if cfg is None:
            return False
        return bool(getattr(cfg, "gemini_api_key", "") or getattr(cfg, "openai_api_key", ""))

    def execute_step(
        self,
        action: str,
        params: Dict[str, Any],
        *,
        runtime: Any,
        on_status: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, object]:
        """Execute a single validated autonomous step."""
        act = (action or "").strip().lower()
        if act == "ui_click":
            if on_status:
                on_status("Clicking UI...")
            target = str(params.get("target") or "")
            res = click_ui_element(target)
            if not res.get("ok") and target and not getattr(runtime, "headless", False):
                if on_status:
                    on_status("Vision Click...")
                from core.vision_click import vision_click_target
                vis_res = vision_click_target(target, llm=getattr(runtime, "llm", None))
                if vis_res.get("ok"):
                    return vis_res
            return res
        if act == "vision_click":
            if on_status:
                on_status("Vision Click...")
            from core.vision_click import vision_click_target
            return vision_click_target(str(params.get("target") or ""), llm=getattr(runtime, "llm", None))
        if act == "ui_type":
            if on_status:
                on_status("Typing...")
            return type_into_ui_element(
                str(params.get("target") or ""),
                str(params.get("text") or ""),
                submit=bool(params.get("submit", False)),
            )
        if act == "type_text":
            if on_status:
                on_status("Typing...")
            from core.desktop_automation import type_text
            return type_text(str(params.get("text") or ""))
        if act == "hotkey":
            if on_status:
                on_status("Shortcut...")
            from core.desktop_automation import press_hotkey
            return press_hotkey(str(params.get("keys") or ""))
        if act == "wait":
            secs = max(0.2, min(5.0, float(params.get("seconds", 1.0))))
            time.sleep(secs)
            return {"ok": True, "output": f"Waited {secs}s"}
        if act == "skill":
            sk = str(params.get("skill") or "").strip()
            sk_act = str(params.get("action") or "").strip()
            args = params.get("args") if isinstance(params.get("args"), dict) else {}
            if on_status:
                on_status(f"Running {sk_act or sk}...")
            return runtime.skills.execute(sk, sk_act, args, context=runtime.skill_context())
        return {"ok": False, "error": f"Unknown agent action: {act}"}

    def execute_confirmed_step(
        self,
        pending_step: Dict[str, object],
        *,
        runtime: Any,
        on_status: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, object]:
        """Run a previously paused sensitive step after explicit user voice/text approval."""
        action = str(pending_step.get("action") or "").strip().lower()
        params = pending_step.get("params") if isinstance(pending_step.get("params"), dict) else {}
        param_check_text = " ".join(str(v) for v in params.values() if v is not None)
        if param_check_text:
            step_verdict = classify_command(param_check_text)
            if not step_verdict.allowed:
                return {
                    "ok": False,
                    "error": f"Hard safety policy blocked this step: {'; '.join(step_verdict.reasons)}",
                }
        res = self.execute_step(action, params, runtime=runtime, on_status=on_status)
        if res.get("ok"):
            detail = str(res.get("output") or res.get("clicked") or "Done").strip()
            return {"ok": True, "output": f"Confirmed step complete, Boss: {detail}"}
        return {"ok": False, "error": str(res.get("error") or "Confirmed step failed.")}

    def run(
        self,
        goal: str,
        *,
        runtime: Any,
        on_status: Optional[Callable[[str], None]] = None,
        require_confirmation: bool = True,
    ) -> Dict[str, object]:
        """Execute a multi-step autonomous goal with live observation, vision fallback, and safety gates."""
        clean_goal = (goal or "").strip()
        if not clean_goal:
            return {"ok": False, "error": "Empty goal.", "steps": []}

        verdict = classify_command(clean_goal)
        if not verdict.allowed:
            return {
                "ok": False,
                "error": f"Safety policy blocked this autonomous goal: {'; '.join(verdict.reasons)}",
                "steps": [],
            }

        history: List[str] = []
        steps_log: List[Dict[str, object]] = []
        system_prompt = (
            "You are JARVIS Autonomous Computer Control Agent. "
            "You control the user's PC step-by-step using Observe -> Think -> Act -> Verify. "
            "Respond ONLY with a single valid JSON object (no markdown prose):\n"
            '1) When goal is finished: {"done": true, "summary": "<short Hinglish/English summary>"}\n'
            '2) To execute a step: {"done": false, "action": "<type>", "params": {...}, "reason": "<short>"}\n'
            "Allowed actions:\n"
            '- "skill": params={"skill": "<skill_name>", "action": "<action_name>", "args": {...}}\n'
            '- "ui_click": params={"target": "<button/tab/link name>"}\n'
            '- "vision_click": params={"target": "<visible text or icon on screen (OCR/Vision)>"}\n'
            '- "ui_type": params={"target": "<input name>", "text": "<text>", "submit": true/false}\n'
            '- "type_text": params={"text": "<text>"}\n'
            '- "hotkey": params={"keys": "ctrl+s"}\n'
            '- "wait": params={"seconds": 1}\n'
            "Never repeat a failing step identically; try an alternative or finish cleanly."
        )

        for step_num in range(1, self.max_steps + 1):
            if on_status:
                on_status(f"Step {step_num}/{self.max_steps}...")

            # 1. OBSERVE (Windows UIA + optional Screen Vision fallback for canvas/web UIs)
            ui_info = inspect_active_window_ui(max_elements=20)
            obs_summary = format_ui_summary(ui_info) or "Active UI telemetry unavailable."
            elements = ui_info.get("elements") if isinstance(ui_info.get("elements"), list) else []
            if (not ui_info.get("ok") or len(elements) < 2) and self._can_use_vision(runtime):
                try:
                    if on_status:
                        on_status("Scanning Screen...")
                    from core.vision import analyze_screen
                    vis = analyze_screen(
                        runtime.llm,
                        f"Briefly list visible window title, buttons, inputs, or errors relevant to: {clean_goal}",
                    )
                    if vis.get("ok") and vis.get("analysis"):
                        obs_summary = f"{obs_summary}\nVisual Screen Analysis: {str(vis['analysis'])[:500]}"
                except Exception:
                    pass

            # 2. THINK
            prompt_parts = [f"User Goal: {clean_goal}", f"Current Screen Observation: {obs_summary}"]
            if history:
                prompt_parts.append("Previous Steps:\n" + "\n".join(history[-5:]))
            prompt_parts.append("Decide the single best next JSON step:")
            llm_resp = runtime.llm.generate(
                "\n\n".join(prompt_parts),
                system=system_prompt,
                tier="fast",
                task_type="planning",
            )
            if getattr(llm_resp, "provider", "offline") == "offline":
                return {
                    "ok": False,
                    "error": "Autonomous multi-step control ke liye koi AI API key configure kijiye (Dashboard -> API Keys).",
                    "steps": steps_log,
                }

            plan = self._parse_plan_json(str(getattr(llm_resp, "text", "") or ""))
            if not plan:
                return {
                    "ok": bool(steps_log),
                    "output": str(getattr(llm_resp, "text", "") or "Autonomous task completed.").strip(),
                    "steps": steps_log,
                }

            if plan.get("done"):
                summary = str(plan.get("summary") or "Task complete ho gaya, Boss.").strip()
                return {"ok": True, "output": summary, "steps": steps_log}

            action = str(plan.get("action") or "").strip().lower()
            params = plan.get("params") if isinstance(plan.get("params"), dict) else {}

            # 3. SAFETY CHECK (hard policy + voice confirmation gate for sensitive actions)
            param_check_text = " ".join(str(v) for v in params.values() if v is not None)
            if param_check_text:
                step_verdict = classify_command(param_check_text)
                if not step_verdict.allowed:
                    msg = f"Step blocked by safety policy: {'; '.join(step_verdict.reasons)}"
                    steps_log.append({"step": step_num, "action": action, "ok": False, "detail": msg})
                    return {"ok": False, "error": msg, "steps": steps_log}

            if require_confirmation and self.is_sensitive_step(action, params):
                desc = str(plan.get("reason") or f"{action} {param_check_text[:80]}").strip()
                return {
                    "ok": True,
                    "needs_confirmation": True,
                    "pending_step": {
                        "action": action,
                        "params": params,
                        "goal": clean_goal,
                        "reason": desc,
                    },
                    "output": (
                        f"Boss, yeh sensitive step hai: {desc}. "
                        "Kya main aage badhun? 'Haan' ya 'Cancel' boliye."
                    ),
                    "steps": steps_log,
                }

            # 4. ACT
            res = self.execute_step(action, params, runtime=runtime, on_status=on_status)

            # 5. VERIFY & RECORD
            step_ok = bool(res.get("ok"))
            detail = str(res.get("output") or res.get("clicked") or res.get("error") or res)[:240]
            steps_log.append({"step": step_num, "action": action, "params": params, "ok": step_ok, "detail": detail})
            history.append(f"Step {step_num} [{action}]: ok={step_ok} -> {detail}")

        last_summary = steps_log[-1]["detail"] if steps_log else "Autonomous steps completed."
        return {"ok": True, "output": f"Steps complete kiye: {last_summary}", "steps": steps_log}
