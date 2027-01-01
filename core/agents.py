"""Controlled Multi-Agent Specialist Swarm running Plan -> Execute -> Verify -> Retry.

Specialists:
- PlannerAgent: decomposes complex goals into bounded steps
- CoderAgent: generates clean code blocks
- ResearchAgent: performs bounded knowledge/web research synthesis
- DiagnosticsAgent: gathers read-only provider and skill health reports
- OperatorAgent: executes allowlisted skills
- VerifierAgent: verifies non-empty successful step outputs
"""
from __future__ import annotations

import concurrent.futures
import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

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

    def plan(
        self,
        goal: str,
        available_skills: List[str],
        experience_hints: Optional[List[Dict[str, object]]] = None,
    ) -> List[AgentStep]:
        hint_block = ""
        if experience_hints:
            hint_lines = []
            for exp in experience_hints[:2]:
                steps_preview = " -> ".join(
                    str(s.get("description") or "")[:60]
                    for s in (exp.get("steps") or [])[:4]
                    if isinstance(s, dict)
                )
                if steps_preview:
                    hint_lines.append(f"- {exp.get('name', 'procedure')}: {steps_preview}")
            if hint_lines:
                hint_block = "\nRelevant verified past procedures (reuse only if preconditions match):\n" + "\n".join(hint_lines) + "\n"
        prompt = (
            f"Break this goal into 1 to 4 concise JSON steps.\n"
            f"Goal: {goal}\n"
            f"Available skills: {', '.join(available_skills)}\n"
            f"{hint_block}"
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
    def __init__(self, skills: SkillsLoader, llm: LLMRouter):
        self.skills = skills
        self.llm = llm

    def execute(self, step: AgentStep, context: Optional[Dict[str, object]] = None) -> Dict[str, object]:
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
    def __init__(
        self,
        llm: LLMRouter,
        skills: SkillsLoader,
        experience_manager: Optional[Any] = None,
        logs_dir: Optional[Path] = None,
    ):
        self.planner = PlannerAgent(llm)
        self.coder = CoderAgent(llm)
        self.researcher = ResearchAgent(llm, skills=skills)
        self.diagnostics = DiagnosticsAgent(llm, skills=skills)
        self.operator = OperatorAgent(skills, llm)
        self.verifier = VerifierAgent()
        self.skills = skills
        self.experience_manager = experience_manager
        self.logs_dir = Path(logs_dir) if logs_dir else None

    @staticmethod
    def _step_fingerprint(step: AgentStep) -> Optional[str]:
        """Build a deterministic fingerprint for skill-backed steps to guard against duplicate calls."""
        if not step.skill or not step.action:
            return None
        try:
            params_key = json.dumps(step.params or {}, sort_keys=True, ensure_ascii=False, default=str)
        except TypeError:
            params_key = str(step.params)
        return f"{step.skill}.{step.action}:{params_key}"

    def _write_turn_trace(self, goal: str, trace: List[Dict[str, object]], all_ok: bool, total_ms: float) -> None:
        if not self.logs_dir:
            return
        try:
            from core.memory import is_sensitive_memory
            turns_dir = self.logs_dir / "turns"
            turns_dir.mkdir(parents=True, exist_ok=True)
            day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            log_file = turns_dir / f"{day}.jsonl"
            safe_goal = "[redacted]" if is_sensitive_memory(goal) else goal[:240]
            record = {
                "ts": datetime.now(timezone.utc).isoformat(),
                "goal": safe_goal,
                "ok": all_ok,
                "total_ms": round(total_ms, 1),
                "step_count": len(trace),
                "steps": [
                    {
                        "step": t.get("step"),
                        "ok": t.get("ok"),
                        "duration_ms": t.get("duration_ms"),
                        "blocked": bool(t.get("blocked")),
                        "duplicate_blocked": bool(t.get("duplicate_blocked")),
                        "timed_out": bool(t.get("timed_out")),
                    }
                    for t in trace
                ],
            }
            with log_file.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            pass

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
        run_deadline_sec: float = 90.0,
    ) -> Dict[str, object]:
        run_started = time.perf_counter()
        enabled_skills = [s for s in self.skills.list_skills() if s.get("enabled", True)]
        available = [str(s["name"]) for s in enabled_skills]
        matched_experiences: List[Dict[str, object]] = []
        if self.experience_manager is not None:
            try:
                matched_experiences = self.experience_manager.find_relevant(goal, limit=2)
            except Exception:
                matched_experiences = []
        steps = self.planner.plan(goal, available, experience_hints=matched_experiences or None)
        trace: List[Dict[str, object]] = []
        all_ok = True
        deadline_exceeded = False
        step_ctx = dict(context) if isinstance(context, dict) else {}
        previous_outputs: List[str] = []
        seen_fingerprints: set[str] = set()

        for step in steps:
            if run_deadline_sec > 0:
                elapsed = time.perf_counter() - run_started
                remaining = run_deadline_sec - elapsed
                if remaining <= 0:
                    deadline_exceeded = True
                    all_ok = False
                    trace.append(
                        {
                            "step": step.id,
                            "description": step.description,
                            "ok": False,
                            "output": f"Run deadline ({run_deadline_sec:.1f}s) exceeded before step {step.id}.",
                            "duration_ms": 0.0,
                            "timed_out": True,
                        }
                    )
                    break
                effective_timeout = min(step_timeout_sec, remaining) if step_timeout_sec > 0 else remaining
            else:
                effective_timeout = step_timeout_sec

            fp = self._step_fingerprint(step)
            if fp is not None and fp in seen_fingerprints:
                all_ok = False
                trace.append(
                    {
                        "step": step.id,
                        "description": step.description,
                        "ok": False,
                        "output": f"Duplicate skill call blocked: {step.skill}.{step.action}",
                        "duration_ms": 0.0,
                        "duplicate_blocked": True,
                    }
                )
                continue

            result: Dict[str, object] = {"ok": False, "error": "not run"}
            passed = False
            step_started = time.perf_counter()
            if previous_outputs:
                step_ctx["previous_outputs"] = list(previous_outputs)
            for _attempt in range(max_retries + 1):
                result = self._execute_with_timeout(step, step_ctx, effective_timeout)
                # Never retry blocked, confirmation-gated, validation-failed, disabled, or timed-out actions.
                if isinstance(result, dict) and (
                    result.get("blocked")
                    or result.get("needs_confirmation")
                    or result.get("timed_out")
                    or result.get("validation_error")
                    or result.get("disabled")
                ):
                    passed = False
                    break
                passed = self.verifier.verify(step, result)
                if passed:
                    break
            if fp is not None:
                seen_fingerprints.add(fp)
            duration_ms = round((time.perf_counter() - step_started) * 1000.0, 1)
            all_ok = all_ok and passed
            out_text = str(result.get("output") or result.get("analysis") or result.get("error") or "")[:500]
            if passed and out_text:
                previous_outputs.append(out_text)
            entry: Dict[str, object] = {
                "step": step.id,
                "description": step.description,
                "skill": step.skill,
                "action": step.action,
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

        total_ms = (time.perf_counter() - run_started) * 1000.0
        self._write_turn_trace(goal, trace, all_ok, total_ms)

        if all_ok and len(trace) >= 2 and self.experience_manager is not None:
            try:
                self.experience_manager.record_experience(goal, trace)
                for exp in matched_experiences:
                    if exp.get("id"):
                        self.experience_manager.mark_used(str(exp["id"]))
            except Exception:
                pass

        summary = "\n".join(f"{t['step']}. [{'OK' if t['ok'] else 'FAIL'}] {t['description']} -> {t['output'][:160]}" for t in trace)
        payload: Dict[str, object] = {"ok": all_ok, "steps": trace, "output": summary, "total_ms": round(total_ms, 1)}
        if deadline_exceeded:
            payload["deadline_exceeded"] = True
        return payload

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
