"""Controlled Multi-Agent Specialist Swarm running Plan -> Execute -> Verify -> Retry.

Specialists:
- PlannerAgent: decomposes complex goals into bounded steps
- CoderAgent: generates clean code blocks
- ResearchAgent: performs bounded knowledge/web research synthesis
- DiagnosticsAgent: gathers read-only provider and skill health reports
- OperatorAgent: executes allowlisted skills/MCP tools
- VerifierAgent: verifies non-empty successful step outputs
"""
from __future__ import annotations

import concurrent.futures
import json
import re
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

from core.llm_clients import LLMRouter
from core.skills_loader import SkillsLoader


@dataclass
class AgentStep:
    id: int
    description: str
    skill: str = ""
    action: str = ""
    params: Dict[str, object] = field(default_factory=dict)


@dataclass
class AgentResult:
    ok: bool
    agent: str
    step_id: int
    output: str = ""
    error: str = ""
    verified: bool = False
    duration_ms: float = 0.0
    timed_out: bool = False


class PlannerAgent:
    def __init__(self, llm: LLMRouter):
        self.llm = llm

    def plan(self, goal: str, available_skills: List[str]) -> List[AgentStep]:
        prompt = (
            f"Break this goal into 1 to 4 concise JSON steps.\n"
            f"Goal: {goal}\n"
            f"Available skills: {', '.join(available_skills)}\n"
            'Respond ONLY with a JSON array like: [{"id":1,"description":"...","skill":"","action":"","params":{}}]'
        )
        resp = self.llm.generate(
            prompt,
            system="You are PlannerAgent. Output strict JSON array only.",
            tier="pro",
            use_cache=False,
            task_type="reasoning",
        )
        if resp.provider != "offline":
            m = re.search(r"\[.*\]", resp.text, flags=re.DOTALL)
            if m:
                try:
                    data = json.loads(m.group(0))
                    if isinstance(data, list) and data:
                        steps: List[AgentStep] = []
                        for idx, item in enumerate(data[:5], start=1):
                            if isinstance(item, dict):
                                raw_params = item.get("params")
                                safe_params = dict(raw_params) if isinstance(raw_params, dict) else {}
                                steps.append(
                                    AgentStep(
                                        id=int(item.get("id", idx)),
                                        description=str(item.get("description", goal)),
                                        skill=str(item.get("skill", "")),
                                        action=str(item.get("action", "")),
                                        params=safe_params,
                                    )
                                )
                        if steps:
                            return steps
                except (json.JSONDecodeError, ValueError, TypeError):
                    pass
        parts = [p.strip() for p in re.split(r"\b(?:and then|aur phir|then)\b", goal, flags=re.IGNORECASE) if p.strip()]
        return [AgentStep(id=i + 1, description=p) for i, p in enumerate(parts or [goal])]


class CoderAgent:
    def __init__(self, llm: LLMRouter):
        self.llm = llm

    def generate_code(self, specification: str, language: str = "python") -> str:
        resp = self.llm.generate(
            f"Write clean, production-ready {language} code for:\n{specification}\nReturn code inside a ```{language}``` block.",
            system="You are CoderAgent. Write minimal, complete, bug-free code with zero placeholders.",
            tier="pro",
            use_cache=False,
            max_tokens=2400,
            task_type="coding",
        )
        if resp.provider == "offline":
            return ""
        m = re.search(r"```(?:\w+)?\s*\n(.*?)```", resp.text, flags=re.DOTALL)
        return (m.group(1) if m else resp.text).strip()


class ResearchAgent:
    """Bounded read-only research specialist."""
    def __init__(self, llm: LLMRouter, skills: Optional[SkillsLoader] = None):
        self.llm = llm
        self.skills = skills

    def research(self, query: str) -> Dict[str, object]:
        clean = (query or "").strip()
        if not clean:
            return {"ok": False, "agent": "research", "error": "Empty research query."}
        resp = self.llm.generate(
            f"Answer this clearly for a normal user (do NOT dump raw data or jargon):\n{clean}\n"
            "1. Give the direct answer first in 1-2 simple sentences matching the user's language.\n"
            "2. Explain any complex terms in plain words (with a quick example if helpful).\n"
            "3. Clearly separate verified live facts from general knowledge you cannot verify.",
            system="You are ResearchAgent. Be factual, concise, and never invent URLs or citations.",
            tier="pro",
            use_cache=True,
            task_type="research",
        )
        if resp.provider == "offline":
            return {
                "ok": False,
                "agent": "research",
                "provider": "offline",
                "error": "No configured model available for research synthesis.",
            }
        return {
            "ok": bool(resp.text.strip()),
            "agent": "research",
            "provider": resp.provider,
            "model": resp.model,
            "output": resp.text.strip(),
            "live_verified": False,
        }


class DiagnosticsAgent:
    """Read-only system and provider diagnostics specialist."""
    def __init__(self, llm: LLMRouter, skills: SkillsLoader):
        self.llm = llm
        self.skills = skills

    def run_check(self) -> Dict[str, object]:
        providers = self.llm.get_provider_status()
        loaded_skills = self.skills.list_skills()
        active_providers = [name for name, info in providers.items() if info.get("status") == "active"]
        configured_providers = [name for name, info in providers.items() if info.get("configured")]
        return {
            "ok": True,
            "agent": "diagnostics",
            "configured_providers": configured_providers,
            "active_providers": active_providers,
            "loaded_skill_count": len(loaded_skills),
            "providers": providers,
            "output": (
                f"Diagnostics OK: {len(configured_providers)} configured providers, "
                f"{len(active_providers)} active, {len(loaded_skills)} skills loaded."
            ),
        }


class OperatorAgent:
    def __init__(self, skills: SkillsLoader, llm: LLMRouter, mcp_bridge=None):
        self.skills = skills
        self.llm = llm
        self.mcp_bridge = mcp_bridge

    def list_mcp_tools(self) -> list[dict]:
        if self.mcp_bridge is None or not getattr(self.mcp_bridge, "enabled", False):
            return []
        return self.mcp_bridge.get_agent_tool_schemas(agent_name="operator")

    def invoke_mcp_tool(self, qualified_name: str, arguments: Optional[dict] = None) -> dict:
        if self.mcp_bridge is None:
            return {"ok": False, "error": "MCP unavailable (offline mode).", "offline": True}
        return self.mcp_bridge.call_tool(qualified_name, arguments, agent_name="operator")

    def execute(self, step: AgentStep, context: Optional[Dict[str, object]] = None) -> Dict[str, object]:
        if step.skill.startswith("mcp::"):
            return self.invoke_mcp_tool(step.skill[len("mcp::"):], step.params)
        if step.skill and step.action:
            return self.skills.execute(step.skill, step.action, step.params, context=context)
        resp = self.llm.generate(
            step.description,
            system="You are OperatorAgent. Complete this step concisely.",
            tier="fast",
            task_type="tool_execution",
        )
        if resp.provider == "offline":
            return {
                "ok": False,
                "error": "No configured model is available to execute this task step.",
                "provider": resp.provider,
            }
        if not resp.text.strip():
            return {"ok": False, "error": "The model returned an empty result.", "provider": resp.provider}
        return {"ok": True, "output": resp.text, "provider": resp.provider}


class VerifierAgent:
    @staticmethod
    def verify(step: AgentStep, result: Dict[str, object]) -> bool:
        if not isinstance(result, dict) or not result.get("ok"):
            return False
        if "output" in result:
            return bool(str(result.get("output") or "").strip())
        if "analysis" in result:
            return bool(str(result.get("analysis") or "").strip())
        if "stdout" in result:
            return bool(str(result.get("stdout") or "").strip())
        return True


class MultiAgentSwarm:
    def __init__(self, llm: LLMRouter, skills: SkillsLoader, mcp_bridge=None):
        self.planner = PlannerAgent(llm)
        self.coder = CoderAgent(llm)
        self.researcher = ResearchAgent(llm, skills=skills)
        self.diagnostics = DiagnosticsAgent(llm, skills=skills)
        self.operator = OperatorAgent(skills, llm, mcp_bridge=mcp_bridge)
        self.verifier = VerifierAgent()
        self.skills = skills

    def _execute_with_timeout(
        self,
        step: AgentStep,
        context: Dict[str, object],
        timeout_sec: float,
    ) -> Dict[str, object]:
        if timeout_sec <= 0:
            return self.operator.execute(step, context=context)
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.operator.execute, step, context)
            try:
                return future.result(timeout=timeout_sec)
            except concurrent.futures.TimeoutError:
                return {
                    "ok": False,
                    "timed_out": True,
                    "error": f"Step {step.id} exceeded {timeout_sec:.1f}s time limit.",
                }

    def run(
        self,
        goal: str,
        max_retries: int = 1,
        context: Optional[Dict[str, object]] = None,
        step_timeout_sec: float = 30.0,
    ) -> Dict[str, object]:
        available = [str(s["name"]) for s in self.skills.list_skills()]
        available.extend(f"mcp::{t['qualified_name']}" for t in self.operator.list_mcp_tools())
        steps = self.planner.plan(goal, available)
        trace: List[Dict[str, object]] = []
        all_ok = True
        step_ctx = dict(context) if isinstance(context, dict) else {}
        previous_outputs: List[str] = []

        for step in steps:
            result: Dict[str, object] = {"ok": False, "error": "not run"}
            passed = False
            step_started = time.perf_counter()
            if previous_outputs:
                step_ctx["previous_outputs"] = list(previous_outputs)
            for _attempt in range(max_retries + 1):
                result = self._execute_with_timeout(step, step_ctx, step_timeout_sec)
                # Never retry blocked, confirmation-gated, or timed-out actions automatically.
                if isinstance(result, dict) and (
                    result.get("blocked") or result.get("needs_confirmation") or result.get("timed_out")
                ):
                    passed = False
                    break
                passed = self.verifier.verify(step, result)
                if passed:
                    break
            duration_ms = round((time.perf_counter() - step_started) * 1000.0, 1)
            all_ok = all_ok and passed
            out_text = str(result.get("output") or result.get("analysis") or result.get("error") or "")[:500]
            if passed and out_text:
                previous_outputs.append(out_text)
            entry: Dict[str, object] = {
                "step": step.id,
                "description": step.description,
                "ok": passed,
                "output": out_text,
                "duration_ms": duration_ms,
            }
            if isinstance(result, dict) and result.get("needs_confirmation"):
                entry["needs_confirmation"] = True
            if isinstance(result, dict) and result.get("blocked"):
                entry["blocked"] = True
            if isinstance(result, dict) and result.get("timed_out"):
                entry["timed_out"] = True
            trace.append(entry)
            if isinstance(result, dict) and (result.get("blocked") or result.get("needs_confirmation")):
                break

        summary = "\n".join(f"{t['step']}. [{'OK' if t['ok'] else 'FAIL'}] {t['description']} -> {t['output'][:160]}" for t in trace)
        return {"ok": all_ok, "steps": trace, "output": summary}

    def run_verified_loop(
        self,
        primary_step: AgentStep,
        fallback_steps: Optional[List[AgentStep]] = None,
        verifier_fn: Optional[Callable[[Dict[str, object]], bool]] = None,
        context: Optional[Dict[str, object]] = None,
        step_timeout_sec: float = 20.0,
    ) -> Dict[str, object]:
        """Execute Observe -> Act -> Verify -> Adapt across primary and fallback steps."""
        candidates = [primary_step] + list(fallback_steps or [])
        ctx = dict(context) if isinstance(context, dict) else {}
        attempts: List[Dict[str, object]] = []

        for idx, candidate in enumerate(candidates, start=1):
            t0 = time.perf_counter()
            res = self._execute_with_timeout(candidate, ctx, step_timeout_sec)
            duration_ms = round((time.perf_counter() - t0) * 1000.0, 1)

            if isinstance(res, dict) and (res.get("blocked") or res.get("needs_confirmation")):
                attempts.append({
                    "attempt": idx,
                    "description": candidate.description,
                    "ok": False,
                    "duration_ms": duration_ms,
                    "stopped_for_safety": True,
                })
                return {
                    "ok": False,
                    "verified": False,
                    "needs_confirmation": bool(res.get("needs_confirmation")),
                    "blocked": bool(res.get("blocked")),
                    "attempts": attempts,
                    "result": res,
                }

            ok = bool(verifier_fn(res)) if verifier_fn is not None else self.verifier.verify(candidate, res)
            attempts.append({
                "attempt": idx,
                "description": candidate.description,
                "ok": ok,
                "duration_ms": duration_ms,
                "timed_out": bool(isinstance(res, dict) and res.get("timed_out")),
            })
            if ok:
                return {
                    "ok": True,
                    "verified": True,
                    "used_fallback": idx > 1,
                    "attempts": attempts,
                    "result": res,
                }
            ctx["last_failure"] = str(res.get("error") if isinstance(res, dict) else res)[:200]

        return {"ok": False, "verified": False, "attempts": attempts, "error": "All primary and fallback steps failed verification."}
