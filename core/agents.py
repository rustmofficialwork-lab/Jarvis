"""4-Agent Specialist Swarm running Plan -> Execute -> Verify -> Retry."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from core.llm_clients import LLMRouter
from core.skills_loader import SkillsLoader


@dataclass
class AgentStep:
    id: int
    description: str
    skill: str = ""
    action: str = ""
    params: Dict[str, object] = field(default_factory=dict)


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
        resp = self.llm.generate(prompt, system="You are PlannerAgent. Output strict JSON array only.", tier="pro", use_cache=False)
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
        )
        if resp.provider == "offline":
            return ""
        m = re.search(r"```(?:\w+)?\s*\n(.*?)```", resp.text, flags=re.DOTALL)
        return (m.group(1) if m else resp.text).strip()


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
        resp = self.llm.generate(step.description, system="You are OperatorAgent. Complete this step concisely.", tier="fast")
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
        self.operator = OperatorAgent(skills, llm, mcp_bridge=mcp_bridge)
        self.verifier = VerifierAgent()
        self.skills = skills

    def run(
        self,
        goal: str,
        max_retries: int = 1,
        context: Optional[Dict[str, object]] = None,
    ) -> Dict[str, object]:
        available = [str(s["name"]) for s in self.skills.list_skills()]
        available.extend(f"mcp::{t['qualified_name']}" for t in self.operator.list_mcp_tools())
        steps = self.planner.plan(goal, available)
        trace: List[Dict[str, object]] = []
        all_ok = True

        for step in steps:
            result: Dict[str, object] = {"ok": False, "error": "not run"}
            passed = False
            for _attempt in range(max_retries + 1):
                result = self.operator.execute(step, context=context)
                passed = self.verifier.verify(step, result)
                if passed:
                    break
            all_ok = all_ok and passed
            trace.append(
                {
                    "step": step.id,
                    "description": step.description,
                    "ok": passed,
                    "output": str(result.get("output") or result.get("error") or "")[:500],
                }
            )

        summary = "\n".join(f"{t['step']}. [{'OK' if t['ok'] else 'FAIL'}] {t['description']} -> {t['output'][:160]}" for t in trace)
        return {"ok": all_ok, "steps": trace, "output": summary}
