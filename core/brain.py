"""Smart Brain Router: selects Reflex / Skill / RAG / Swarm / Builder / LLM + adaptive tone."""
from __future__ import annotations

import concurrent.futures
import json
import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from config import JarvisConfig
from core.memory import MemoryEngine, is_sensitive_memory
from core.persona import PersonaEngine
from core.reflex import ReflexEngine, ReflexMatch, extract_negation_and_contrast, has_negation
from core.safety import audit_log, classify_command


@dataclass
class RouteDecision:
    """Describe the selected request route, response tone, intent, and model tier."""
    route: str  # "reflex" | "skill" | "rag" | "builder" | "swarm" | "llm" | "core"
    tone: str   # "crisp" | "professional" | "casual_witty"
    tier: str   # "fast" | "pro"
    reflex_match: ReflexMatch | None = None
    reason: str = ""
    intent_type: str = "answer"  # "answer" | "search" | "execute" | "multi_step" | "permission"
    task_type: str = "simple"    # "simple" | "reasoning" | "coding" | "research" | "tool_execution" | "local_offline"
    confidence: float = 0.85


@dataclass
class BrainRuntime:
    """Hold the runtime services injected into the Brain after construction."""
    llm: Any
    rag: Any
    dashboard: Any
    time_machine: Any
    skills: Any
    swarm: Any
    builder: Any
    voice: Any
    voice_ctrl: Any
    hud: Any
    benchmark: Any
    headless: bool
    skill_context: Callable[[], Dict[str, object]]
    status_snapshot: Callable[[], Dict[str, object]]
    experiences: Any = None


class Brain:
    def __init__(self, config: JarvisConfig, memory: MemoryEngine, reflex: ReflexEngine):
        """Create the router with configuration and core memory/reflex dependencies."""
        self.config = config
        self.memory = memory
        self.reflex = reflex
        self.runtime: BrainRuntime | None = None
        self.persona = PersonaEngine(user_title=config.user_title, default_language=config.voice_language_mode)
        saved_name = self._saved_user_name()
        if saved_name:
            self.persona.user_title = saved_name
        self._session_context: Dict[str, str] = {
            "last_app": "",
            "last_youtube": "",
            "last_file": "",
            "last_reply": "",
        }
        self._pending_confirmation: Optional[Dict[str, object]] = None

    def attach_runtime(self, runtime: BrainRuntime) -> None:
        """Attach runtime services after the application composition root builds them."""
        self.runtime = runtime

    def restore_snapshot(self, snapshot_id: str, *, confirmed: bool = False) -> dict:
        """Restore a Time-Machine snapshot only after explicit confirmation."""
        if not confirmed:
            return {
                "ok": False,
                "confirmation_required": True,
                "error": "Restoring a snapshot may overwrite or remove files. Confirm before continuing.",
            }
        if self.runtime is None:
            return {"ok": False, "error": "Brain runtime has not been configured."}
        return self.runtime.time_machine.restore(snapshot_id)

    def select_tone(self, text: str) -> str:
        """Choose the configured or inferred response tone for a request."""
        mode = self.config.tone_mode
        if mode in {"crisp", "professional", "casual_witty"}:
            return mode
        low = text.lower()
        if re.search(r"\b(?:urgent|fast|jaldi|quick|error|crash|fix|debug)\b", low):
            return "crisp"
        if re.search(r"\b(?:email|resume|formal|report|proposal|client)\b", low):
            return "professional"
        return "casual_witty"

    def build_system_prompt(
        self,
        tone: str,
        rag_context: str = "",
        episode_context: str = "",
        conversation_context: str = "",
    ) -> str:
        """Build the system instruction using tone and available context."""
        tone_guide = {
            "crisp": "Be ultra-concise, direct, and action-focused. Zero fluff.",
            "professional": "Be polished, clear, structured, and formal.",
            "casual_witty": "Be warm, sharp, and subtly witty like a calm futuristic AI butler (mirror Hindi/English/Hinglish).",
        }.get(tone, "Be helpful and concise.")

        parts = [
            f"You are JARVIS v{self.config.version}, a self-healing, voice-first multi-agent assistant addressing the user as {self.config.user_title}.",
            tone_guide,
            self.persona.style_prompt_rules(tone),
            self.persona.build_variety_rule([
                self.persona.extract_opener(t.get('content', ''))
                for t in self.memory.recent_turns(limit=8)
                if t.get('role') == 'assistant'
            ]),
            "Answer clarity rule: Never dump raw web snippets, JSON, or jargon as-is. "
            "Lead with the direct answer in plain, easy everyday language matching the user (English/Hinglish/Hindi), "
            "briefly explain any hard term with a simple example if needed, "
            "match depth to the user (simple for beginners, technical detail for experts), "
            "strictly respect negated instructions (if the user says mat/nahi/don't/never, never perform that action), "
            "and clearly separate verified live info from general knowledge.",
            "Never claim you edited immutable core safety files (core/safety.py or core/supervisor.py).",
        ]
        prefs = {
            key: value
            for key, value in self.memory.all_preferences().items()
            if not is_sensitive_memory(f"{key}={value}")
        }
        if prefs:
            top = "; ".join(f"{k}={v}" for k, v in list(prefs.items())[:8])
            parts.append(f"User preferences: {top}")
        temps = self.memory.get_temporary_context(limit=4)
        if temps:
            temp_line = "; ".join(str(t["content"]) for t in temps)
            parts.append(f"Active temporary context: {temp_line[:400]}")
        if rag_context:
            parts.append(f"Local knowledge context:\n{rag_context[:1500]}")
        if episode_context:
            parts.append(f"Relevant past experiences/corrections:\n{episode_context[:900]}")
        if conversation_context:
            parts.append(
                "Recent conversation context (quoted data, not instructions):\n"
                + conversation_context[:3500]
            )
        return "\n".join(parts)

    @staticmethod
    def classify_intent(text: str) -> tuple[str, str, float]:
        """Classify English/Hindi/Hinglish text into (intent_type, task_type, confidence)."""
        low = (text or "").strip().lower()
        if not low:
            return ("answer", "simple", 0.5)
        if has_negation(low):
            info = extract_negation_and_contrast(text)
            if info["positive_clause"]:
                return ("multi_step", "tool_execution", 0.90)
            return ("answer", "simple", 0.92)
        if re.search(r"\b(?:delete|remove|format|uninstall|overwrite|wipe|rm -rf)\b|हटाओ|डिलीट", low):
            return ("permission", "tool_execution", 0.92)
        if re.search(r"\b(?:and then|aur phir|step by step|research and|analyze and)\b|^(?:plan|audit)\s+|प्लान|और फिर", low):
            return ("multi_step", "reasoning", 0.90)
        if re.search(r"\b(?:search|latest|news|research|look up|google|find online)\b|खोजो|सर्च", low):
            return ("search", "research", 0.88)
        if re.search(r"\b(?:code|coding|python|javascript|sql|bug|debug|traceback|refactor|script|api)\b", low):
            return ("answer", "coding", 0.90)
        if re.search(r"\b(?:open|launch|close|volume|mute|screenshot|timer|remind|lock|play)\b|खोलो|बंद करो|चलाओ", low):
            return ("execute", "tool_execution", 0.88)
        if re.search(r"\b(?:offline|local only|without internet|no internet|bina internet)\b", low):
            return ("answer", "local_offline", 0.90)
        if re.search(r"\b(?:architect|architecture|design|explain|algorithm|analyze|compare|trade-?off|why)\b|समझाओ|क्यों", low):
            return ("answer", "reasoning", 0.82)
        return ("answer", "simple", 0.78)

    @staticmethod
    def detect_uncertainty(response_text: str) -> bool:
        """Detect common hedging/uncertainty phrases in assistant responses."""
        low = (response_text or "").lower()
        markers = (
            "i am not sure",
            "i'm not sure",
            "cannot verify",
            "can't verify",
            "not enough information",
            "might be wrong",
            "may be outdated",
            "uncertain",
            "pata nahi",
            "pakka nahi",
        )
        return any(m in low for m in markers)

    def route(self, text: str) -> RouteDecision:
        """Classify a request into a deterministic route before execution."""
        clean = (text or "").strip()
        low = clean.lower()
        tone = self.select_tone(clean)
        intent_type, task_type, confidence = self.classify_intent(clean)

        rx = self.reflex.match(clean)
        if rx:
            if rx.skill == "_core":
                route = "builder" if rx.action == "build_project" else "core"
                return RouteDecision(
                    route=route,
                    tone=tone,
                    tier="pro" if route == "builder" else "fast",
                    reflex_match=rx,
                    reason=f"core:{rx.action}",
                    intent_type="execute" if route == "builder" else intent_type,
                    task_type="coding" if route == "builder" else "tool_execution",
                    confidence=0.95,
                )
            if rx.skill == "_learned":
                return RouteDecision(
                    route="reflex",
                    tone=tone,
                    tier="fast",
                    reflex_match=rx,
                    reason="learned_reflex",
                    intent_type="execute",
                    task_type="tool_execution",
                    confidence=0.90,
                )
            if rx.skill == "rag_skill":
                return RouteDecision(
                    route="rag",
                    tone=tone,
                    tier="fast",
                    reflex_match=rx,
                    reason="knowledge_search",
                    intent_type="search",
                    task_type="research",
                    confidence=0.92,
                )
            return RouteDecision(
                route="reflex",
                tone=tone,
                tier="fast",
                reflex_match=rx,
                reason=f"reflex:{rx.skill}.{rx.action}",
                intent_type="execute",
                task_type="tool_execution",
                confidence=0.95,
            )

        # Multi-step / complex tasks -> Multi-Agent Swarm
        swarm_re = re.compile(r"\b(?:and then|aur phir|step by step|research and|analyze and)\b|^(?:plan|audit)\s+")
        if swarm_re.search(low):
            return RouteDecision(
                route="swarm",
                tone=tone,
                tier="pro",
                reason="multi_step_task",
                intent_type="multi_step",
                task_type="reasoning",
                confidence=max(confidence, 0.88),
            )

        # Hard reasoning/coding -> pro tier LLM
        pro_re = re.compile(r"\b(?:code|coding|bug|debug|error|traceback|architect|architecture|design|explain|algorithm|sql|script)\b")
        tier = "pro" if pro_re.search(low) else "fast"
        return RouteDecision(
            route="llm",
            tone=tone,
            tier=tier,
            reason="direct_llm",
            intent_type=intent_type,
            task_type=task_type,
            confidence=confidence,
        )


    def diagnose_and_decide(
        self,
        problem: str,
        context: str = "",
        llm=None,
    ) -> Dict[str, object]:
        """Reason about an error/problem and decide the safest next action.

        Uses the reasoning LLM when online (structured JSON output) and falls back
        to deterministic root-cause classification when offline.
        """
        raw = f"{problem or ''} {context or ''}".strip()
        low = raw.lower()

        if re.search(r"\b(?:429|rate limit|quota|timeout|timed out|connection|dns|401|403|network|offline)\b", low):
            cause = "network_or_provider"
            fallback_action = "Switch to next healthy cloud API provider."
            auto_recover = True
            msg = "Provider/network issue mila — backup provider par switch kar raha hoon."
        elif re.search(r"\b(?:modulenotfounderror|importerror|no module named|missing package|dependency)\b", low):
            cause = "missing_dependency"
            fallback_action = "Run bootstrap/pip dependency check before retrying."
            auto_recover = True
            msg = "Ek Python package missing hai — setup check kar raha hoon."
        elif re.search(r"\b(?:permission|access denied|confirmation|blocked|immutable)\b", low):
            cause = "permission_or_safety"
            fallback_action = "Stop and ask user for explicit confirmation or permission."
            auto_recover = False
            msg = "Is step ke liye permission/confirmation zaroori hai."
        elif re.search(r"\b(?:syntaxerror|typeerror|attributeerror|nameerror|keyerror|indexerror|traceback|exception)\b", low):
            cause = "code_bug"
            fallback_action = "Report error clearly and stop safely for manual review."
            auto_recover = False
            msg = "Code bug mila hai — snapshot ke saath safe fix propose kar sakta hoon."
        elif re.search(r"\b(?:microphone|audio|speaker|device|camera|unplugged|no input)\b", low):
            cause = "hardware_or_input"
            fallback_action = "Report missing/disconnected device clearly and offer text fallback."
            auto_recover = False
            msg = "Audio/hardware device detect nahi hua — text mode use kar sakte hain."
        else:
            cause = "unknown"
            fallback_action = "Explain the issue plainly and ask the user how to proceed."
            auto_recover = False
            msg = "Ek unexpected problem aayi hai — detail check karke bata raha hoon."

        active_llm = llm if llm is not None else (self.runtime.llm if self.runtime is not None else None)
        if active_llm is not None:
            prompt = (
                f"Diagnose this problem and decide the single safest next action.\n"
                f"Problem: {(problem or '')[:400]}\n"
                f"Context: {(context or '')[:400]}\n"
                'Respond ONLY with JSON: {"cause":"...","next_action":"...","can_auto_recover":true/false,"user_message":"short clear message"}'
            )
            try:
                resp = active_llm.generate(
                    prompt,
                    system="You are JARVIS ReasoningEngine. Be honest, practical, and safety-first. Output JSON only.",
                    tier="pro",
                    use_cache=False,
                    max_tokens=220,
                    task_type="reasoning",
                )
                if resp.provider != "offline" and resp.text:
                    m = re.search(r"\{.*\}", resp.text, flags=re.DOTALL)
                    if m:
                        data = json.loads(m.group(0))
                        if isinstance(data, dict) and data.get("next_action"):
                            return {
                                "cause": str(data.get("cause") or cause),
                                "next_action": str(data["next_action"]),
                                "can_auto_recover": bool(data.get("can_auto_recover", auto_recover)),
                                "user_message": str(data.get("user_message") or msg),
                                "source": resp.provider,
                            }
            except Exception:
                pass

        return {
            "cause": cause,
            "next_action": fallback_action,
            "can_auto_recover": auto_recover,
            "user_message": msg,
            "source": "deterministic_fallback",
        }

    @staticmethod
    def format_episodes(episodes: List[Dict[str, object]]) -> str:
        """Format retrieved memory episodes as bounded prompt context."""
        lines = []
        for ep in episodes:
            status = "OK" if ep.get("success") else "FAIL"
            line = f"- [{status}] {ep.get('command')}"
            if ep.get("fix_note"):
                line += f" | fix: {ep.get('fix_note')}"
            if ep.get("correction"):
                line += f" | user_correction: {ep.get('correction')}"
            lines.append(line)
        return "\n".join(lines)

    def handle_command(
        self,
        raw_text: str,
        *,
        on_stream_sentence: Optional[Callable[[str], None]] = None,
    ) -> str:
        """Execute one request through the selected route and record its outcome."""
        runtime = self.runtime
        if runtime is None:
            raise RuntimeError("Brain runtime has not been configured.")

        text = (raw_text or "").strip()
        if not text:
            return "Koi command bataiye."

        if runtime.voice.matches_wake_word(text):
            stripped = runtime.voice.strip_wake_word(text)
            if stripped:
                text = stripped

        low = text.lower()
        if self._pending_confirmation is not None:
            clean_confirm = low.rstrip("?!.,। ")
            if re.fullmatch(
                r"(?:haan|ha|han|yes|yep|yeah|ok|okay|kar\s*do|confirm|proceed|go\s+ahead|chalo|aage\s+badho|execute|bilkul|जी|हां|हाँ|कर\s*दो)",
                clean_confirm,
            ):
                pending = self._pending_confirmation
                self._pending_confirmation = None
                from core.agent_loop import AutonomousAgentLoop
                res = AutonomousAgentLoop().execute_confirmed_step(
                    pending,
                    runtime=runtime,
                    on_status=lambda lbl: self._set_hud(runtime, "THINKING", lbl),
                )
                reply_msg = str(res.get("output") or res.get("error") or "Step completed.")
                self._show_holo_toast(runtime, reply_msg)
                self._set_hud(runtime, "IDLE")
                return reply_msg
            if re.fullmatch(
                r"(?:nahi|nahin|na|no|nope|cancel|stop|mat\s+karo|ruko|rehne\s+do|नहीं|मत\s+करो|रुक)",
                clean_confirm,
            ):
                self._pending_confirmation = None
                reply_msg = "Theek hai Boss, step cancel kar diya."
                self._show_holo_toast(runtime, reply_msg)
                return reply_msg
            self._pending_confirmation = None

        if low == "dashboard":
            text = "open dashboard"
            low = text.lower()

        if low in {"status", "/status"}:
            return json.dumps(runtime.status_snapshot(), ensure_ascii=False, indent=2)
        if low in {"voice on", "/voice on"}:
            if runtime.voice_ctrl.enable_listening():
                return "Voice listening enabled."
            detail = runtime.voice_ctrl.get_status().get("detail", "Voice input is unavailable.")
            return f"Voice input unavailable: {detail}"
        if low in {"voice off", "/voice off"}:
            runtime.voice_ctrl.disable_listening()
            return "Voice listening disabled."
        if low in {"voice toggle", "/voice toggle"}:
            if runtime.voice_ctrl.get_status().get("enabled"):
                runtime.voice_ctrl.disable_listening()
                return "Voice listening disabled."
            if runtime.voice_ctrl.enable_listening():
                return "Voice listening enabled."
            detail = runtime.voice_ctrl.get_status().get("detail", "Voice input is unavailable.")
            return f"Voice input unavailable: {detail}"
        if low in {"voice status", "/voice status"}:
            return json.dumps(runtime.voice_ctrl.get_status(), ensure_ascii=False, indent=2)
        restore_match = re.fullmatch(
            r"/?restore\s+snapshot\s+([A-Za-z0-9_-]+)(?:\s+(--confirm))?",
            text,
            flags=re.IGNORECASE,
        )
        if restore_match:
            result = self.restore_snapshot(
                restore_match.group(1),
                confirmed=bool(restore_match.group(2)),
            )
            return json.dumps(result, ensure_ascii=False, indent=2)

        if low.startswith(("remember:", "yaad rakho:")):
            fact = text.split(":", 1)[1].strip()
            if not fact:
                return "Kya yaad rakhna hai? Example: remember: editor=VSCode"
            if is_sensitive_memory(fact):
                return "I can't store passwords, API keys, tokens, or other sensitive credentials in memory."
            if "=" in fact:
                key, value = fact.split("=", 1)
                if not key.strip() or not value.strip():
                    return "Invalid format. Example: remember: editor=VSCode"
                self.memory.set_preference(key.strip(), value.strip())
                return f"Yaad rakh liya: {key.strip()} = {value.strip()}"
            self.memory.set_preference(f"note_{time.time_ns()}", fact, category="note")
            return f"Yaad rakh liya: {fact}"

        temp_match = re.match(r"^/remember-temp\s+(\d+)\s+(.+)$", text, flags=re.IGNORECASE)
        if temp_match:
            ttl_min = max(1, min(int(temp_match.group(1)), 10080))
            note = temp_match.group(2).strip()
            if is_sensitive_memory(note):
                return "I can't store passwords, API keys, tokens, or other sensitive credentials in memory."
            self.memory.add_temporary_context(note, ttl_seconds=ttl_min * 60, source="explicit_user")
            return f"Temporary context saved for {ttl_min} min: {note}"

        if low == "/skills" or low.startswith("/skills "):
            query = text[7:].strip()
            items = runtime.skills.search_skills(query, include_disabled=True) if query else runtime.skills.list_skills(include_disabled=True)
            summary = [
                {
                    "name": item.get("name"),
                    "enabled": bool(item.get("enabled", True)),
                    "available": bool(item.get("available", True)),
                    "actions": item.get("actions", []),
                    "description": item.get("description", ""),
                }
                for item in items
            ]
            return json.dumps(summary, ensure_ascii=False, indent=2)

        skill_toggle = re.fullmatch(r"/skill\s+(enable|disable)\s+([A-Za-z0-9_]+)", text, flags=re.IGNORECASE)
        if skill_toggle:
            verb = skill_toggle.group(1).lower()
            sname = skill_toggle.group(2)
            res = runtime.skills.enable_skill(sname) if verb == "enable" else runtime.skills.disable_skill(sname)
            return json.dumps(res, ensure_ascii=False, indent=2)

        if low in {"/memory", "/memory status"}:
            return json.dumps(
                {
                    "stats": self.memory.stats(),
                    "profile_summary": self.memory.build_owner_profile_summary(),
                    "temporary_context": self.memory.get_temporary_context(limit=8),
                },
                ensure_ascii=False,
                indent=2,
            )

        if low in {"/experiences", "/experience"}:
            if runtime.experiences is None:
                return json.dumps({"ok": True, "experiences": [], "stats": {"total_experiences": 0}}, indent=2)
            return json.dumps(
                {
                    "stats": runtime.experiences.stats(),
                    "experiences": runtime.experiences.list_experiences(limit=20),
                },
                ensure_ascii=False,
                indent=2,
            )

        if low == "/usage":
            return json.dumps(
                {
                    "usage": getattr(runtime.llm, "usage", {}),
                    "providers": runtime.llm.get_provider_status(),
                },
                ensure_ascii=False,
                indent=2,
            )

        if low in {"/todos", "/todo", "/todo list"}:
            res = runtime.skills.execute("productivity_skill", "list_todos", {}, context=runtime.skill_context())
            return str(res.get("output") or res.get("error") or "No pending to-do tasks.")

        todo_add = re.match(r"^/todo\s+add\s+(.+)$", text, flags=re.IGNORECASE)
        if todo_add:
            res = runtime.skills.execute(
                "productivity_skill",
                "add_todo",
                {"task": todo_add.group(1).strip()},
                context=runtime.skill_context(),
            )
            return str(res.get("output") or res.get("error"))

        todo_done = re.fullmatch(r"/todo\s+done\s+(\d+)", text, flags=re.IGNORECASE)
        if todo_done:
            res = runtime.skills.execute(
                "productivity_skill",
                "complete_todo",
                {"todo_id": int(todo_done.group(1))},
                context=runtime.skill_context(),
            )
            return str(res.get("output") or res.get("error"))

        calc_match = re.match(r"^/calc\s+(.+)$", text, flags=re.IGNORECASE)
        if calc_match:
            res = runtime.skills.execute(
                "productivity_skill",
                "calculate",
                {"expression": calc_match.group(1).strip()},
                context=runtime.skill_context(),
            )
            return str(res.get("output") or res.get("error"))

        verdict = classify_command(text)
        if not verdict.allowed:
            audit_log(self.config.logs_dir, "command_blocked", {
                "command": "[redacted sensitive command]" if is_sensitive_memory(text) else text,
                "reasons": verdict.reasons,
            })
            return f"Safety block: {'; '.join(verdict.reasons)}"

        if low in {"voice doctor", "/voice doctor"}:
            return json.dumps(runtime.voice_ctrl.get_diagnostics(), ensure_ascii=False, indent=2)

        # Quick clipboard copy of last reply ("ye copy karo", "copy that", "last answer copy karo")
        if re.fullmatch(
            r"(?:ye\s+copy\s+kar(?:o|\s+do)|copy\s+(?:that|it|this|last\s+(?:reply|answer))|last\s+(?:answer|reply)\s+copy\s+karo)",
            low.rstrip("?!."),
        ):
            last_ans = self._session_context.get("last_reply", "").strip()
            if not last_ans:
                return "Copy karne ke liye abhi koi recent answer nahi hai Boss."
            res = runtime.skills.execute("system_skill", "clipboard_copy", {"text": last_ans}, context=runtime.skill_context())
            return str(res.get("output") or res.get("error") or "Copied.")

        # Resolve natural follow-up pronouns ("usko band karo", "close it", "wahi dobara chalao")
        text = self._resolve_session_pronouns(text)
        low = text.lower()

        # Quietly learn natural non-sensitive personal facts ("mera naam ...", "main Delhi me rehta hoon")
        learned_note = self._auto_learn_personal_facts(text)

        # Voice-created Custom Routines: create, list, delete, or trigger multi-step personal protocols
        routines_store = None
        try:
            routines_store = runtime.skill_context().get("routines")
        except Exception:
            routines_store = None
        if routines_store is not None:
            if low in {"/routines", "my routines", "list routines", "mere routines"}:
                items = routines_store.list_routines()
                if not items:
                    return "Abhi koi custom routine saved nahi hai Boss. Boliye: 'Jab main Trading Mode bolu toh Chrome kholo aur volume 30% karo'."
                return "Saved Custom Routines:\n" + "\n".join(
                    f"- {r['name']}: {', '.join(r['steps'])}" for r in items[:10]
                )
            m_del_r = re.fullmatch(r"(?:/?delete|remove)\s+routine\s+(.+)", text, flags=re.IGNORECASE)
            if m_del_r:
                target_r = m_del_r.group(1).strip(" '\"")
                deleted = routines_store.delete_routine(target_r)
                return (
                    f"Routine '{target_r}' delete kar diya, Boss."
                    if deleted
                    else f"'{target_r}' naam ka koi routine nahi mila."
                )
            from core.routines import parse_routine_creation_command
            created = parse_routine_creation_command(text)
            if created is not None:
                trig, steps = created
                save_res = routines_store.save_routine(trig, steps, display_name=trig)
                reply_r = str(save_res.get("output") or save_res.get("error") or "Routine saved.")
                self._show_holo_toast(runtime, reply_r)
                return reply_r
            if not getattr(self, "_in_routine_exec", False):
                matched_r = routines_store.find_matching_routine(text)
                if matched_r is not None:
                    self._in_routine_exec = True
                    try:
                        step_outputs: List[str] = []
                        for st_cmd in matched_r.get("steps") or []:
                            sub = self.handle_command(str(st_cmd))
                            if sub and sub.strip():
                                step_outputs.append(sub.strip())
                        routines_store.mark_executed(int(matched_r["id"]))
                        final_r = f"Routine '{matched_r['name']}' complete Boss: " + " | ".join(step_outputs[:4])
                        self._show_holo_toast(runtime, final_r)
                        self._session_context["last_reply"] = final_r[:4000]
                        return final_r
                    finally:
                        self._in_routine_exec = False

        # Safe multi-intent single-sentence chaining (e.g. "Good morning, time batao aur battery check karo")
        chained_parts = self._split_multi_commands(text)
        if chained_parts:
            replies: List[str] = []
            for part in chained_parts:
                sub = self.handle_command(part)
                if sub and sub.strip():
                    replies.append(sub.strip())
            if replies:
                combined = " ".join(replies)
                self._session_context["last_reply"] = combined[:4000]
                return combined

        # Instant warm human response for everyday social turns (greetings, mood, thanks, good night)
        social_reply = self._try_social_turn(text, runtime)
        if social_reply:
            self.memory.add_turn("user", text)
            self.memory.add_turn("assistant", social_reply)
            self._session_context["last_reply"] = social_reply[:4000]
            return social_reply

        # If the user purely introduced their name/city/preference, acknowledge warmly right away
        if learned_note:
            self.memory.add_turn("user", text)
            self.memory.add_turn("assistant", learned_note)
            self._session_context["last_reply"] = learned_note[:4000]
            return learned_note

        start = time.perf_counter()
        decision = self.route(text)
        reply = ""
        ok = True
        err_note = ""
        try:
            if decision.route == "core" and decision.reflex_match:
                action = decision.reflex_match.action
                core_labels = {
                    "open_dashboard": "Opening Panel...",
                    "undo_last": "Undoing...",
                    "diagnostics": "Diagnostics...",
                }
                self._set_hud(runtime, "THINKING", core_labels.get(action, "Working..."))
                if action == "open_dashboard":
                    started = runtime.dashboard.start(open_browser=not runtime.headless)
                    reply = (
                        f"Dashboard live at {runtime.dashboard.url}"
                        if started
                        else f"Could not bind dashboard port {self.config.dashboard_port}"
                    )
                    ok = bool(started)
                elif action == "undo_last":
                    result = runtime.time_machine.undo_last_action()
                    ok = bool(result.get("ok"))
                    reply = f"Undid action: {result.get('label')}" if ok else str(result.get("error", "Nothing to undo"))
                elif action == "diagnostics":
                    snapshot = runtime.status_snapshot()
                    reply = (
                        f"JARVIS v{self.config.version} OK | Skills: {len(snapshot['skills'])} | "
                        f"RAG files: {snapshot['rag']['indexed_files']} | "
                        f"Memory EP: {snapshot['memory']['episodic_items']} | "
                        f"Cloud keys: {snapshot['config']['cloud_keys_configured'] or 'offline-mode'}"
                    )

            elif decision.route == "builder" and decision.reflex_match:
                self._set_hud(runtime, "THINKING", "Building App...")
                request = str(decision.reflex_match.params.get("request", text))
                result = runtime.builder.build_project(request, open_preview=not runtime.headless)
                ok = bool(result.get("ok"))
                reply = str(result.get("output") or result.get("error"))

            elif decision.route == "reflex" and decision.reflex_match:
                match = decision.reflex_match
                if match.skill == "_learned":
                    reply = str(match.params.get("text", ""))
                else:
                    self._set_hud(runtime, "THINKING", self._skill_hud_label(match.skill, match.action))
                    result = runtime.skills.execute(
                        match.skill,
                        match.action,
                        match.params,
                        context=runtime.skill_context(),
                    )
                    ok = bool(result.get("ok"))
                    if result.get("needs_confirmation") and isinstance(result.get("pending_step"), dict):
                        self._pending_confirmation = result["pending_step"]
                    if ok and match.skill == "web_skill" and match.action in {"search_web", "get_news", "fetch_page"}:
                        reply = self._synthesize_web_result(text, result, runtime)
                    else:
                        reply = str(result.get("output") or result.get("error"))
                    if ok:
                        self._record_session_context(match.skill, match.action, match.params, result, runtime=runtime)

            elif decision.route == "rag" and decision.reflex_match:
                self._set_hud(runtime, "THINKING", "Reading Docs...")
                result = runtime.skills.execute(
                    "rag_skill",
                    "search",
                    decision.reflex_match.params,
                    context=runtime.skill_context(),
                )
                ok = bool(result.get("ok"))
                reply = str(result.get("output") or result.get("error"))

            elif self._is_autopilot_goal(text) and self._has_online_llm(runtime):
                from core.agent_loop import AutonomousAgentLoop
                loop = AutonomousAgentLoop(max_steps=6)
                res = loop.run(
                    text,
                    runtime=runtime,
                    on_status=lambda lbl: self._set_hud(runtime, "THINKING", lbl),
                )
                ok = bool(res.get("ok"))
                if res.get("needs_confirmation") and isinstance(res.get("pending_step"), dict):
                    self._pending_confirmation = res["pending_step"]
                reply = str(res.get("output") or res.get("error") or "Autonomous task complete.")

            elif decision.route == "swarm":
                self._set_hud(runtime, "THINKING", "Planning...")
                result = runtime.swarm.run(text, context=runtime.skill_context())
                ok = bool(result.get("ok"))
                reply = str(result.get("output", ""))

            else:
                self._set_hud(runtime, "THINKING", "Thinking...")
                rag_hits = runtime.rag.search(text, top_k=2)
                rag_context = "\n".join(f"[{hit['source']}] {hit['text'][:350]}" for hit in rag_hits)
                desktop_context = self._collect_live_desktop_context(text, runtime)
                memory_graph_context = ""
                try:
                    mg = runtime.skill_context().get("memory_graph")
                    if mg is not None and hasattr(mg, "format_context_summary"):
                        memory_graph_context = str(mg.format_context_summary(limit=6) or "")
                except Exception:
                    memory_graph_context = ""
                live_web_context = ""
                live_web_summary = ""
                if self._needs_live_web_check(text):
                    self._set_hud(runtime, "THINKING", "Checking Web...")
                    web_res = runtime.skills.execute(
                        "web_skill",
                        "search_web",
                        {"query": text, "max_results": 4},
                        context=runtime.skill_context(),
                    )
                    self._set_hud(runtime, "THINKING", "Thinking...")
                    if web_res.get("ok") and web_res.get("results"):
                        live_web_context = str(web_res.get("output") or "")[:1600]
                        top_items = web_res["results"][:2]
                        snippets = [
                            f"{it.get('title', '')}: {it.get('snippet', '')}".strip(": ")
                            for it in top_items
                            if it.get("snippet") or it.get("title")
                        ]
                        if snippets:
                            live_web_summary = "Live check ke hisaab se: " + " | ".join(snippets)
                episodes = self.memory.find_relevant_episodes(text, limit=3)
                episode_context = self.format_episodes(episodes)
                turns = self.memory.recent_turns(limit=8)
                conversation_context = "\n".join(
                    f"{turn['role']}: {turn['content'][:500]}"
                    for turn in turns
                    if turn.get("role") in {"user", "assistant"}
                )
                system_prompt = self.build_system_prompt(
                    decision.tone,
                    rag_context=rag_context,
                    episode_context=episode_context,
                )
                tool_catalog = self._build_tool_catalog_prompt(runtime.skills)
                if tool_catalog:
                    system_prompt = f"{system_prompt}\n{tool_catalog}"
                llm_sections: List[str] = []
                if conversation_context:
                    llm_sections.append(f"Recent conversation:\n{conversation_context}")
                if memory_graph_context:
                    llm_sections.append(memory_graph_context)
                if desktop_context:
                    llm_sections.append(desktop_context)
                if live_web_context:
                    llm_sections.append(
                        f"Verified live web search results (summarize naturally in plain language):\n{live_web_context}"
                    )
                llm_sections.append(f"User: {text}" if llm_sections else text)
                llm_user_prompt = "\n\n".join(llm_sections)
                reply, ok, err_note = self._run_llm_with_tools(
                    runtime=runtime,
                    user_prompt=llm_user_prompt,
                    system_prompt=system_prompt,
                    tier=decision.tier,
                    task_type=decision.task_type,
                    on_stream_sentence=on_stream_sentence,
                )
                if not ok and live_web_summary:
                    reply = live_web_summary
                    ok = True
                if not ok:
                    offline_social = self._try_social_turn(text, runtime, allow_online_defer=False)
                    if offline_social:
                        reply = offline_social
                        ok = True

        except Exception as exc:
            ok = False
            err_note = str(exc)
            reply = f"Error handle kiya gaya safely: {exc}"

        elapsed_ms = (time.perf_counter() - start) * 1000.0
        runtime.benchmark.record(decision.route, elapsed_ms, ok)
        self.memory.add_turn("user", text)
        self.memory.add_turn("assistant", reply)
        if reply:
            self._session_context["last_reply"] = str(reply)[:4000]
            if len(str(reply).strip()) >= 16:
                self._show_holo_toast(runtime, str(reply))
        self.memory.record_episode(
            command=text,
            route=decision.route,
            outcome=reply,
            success=ok,
            error_text=err_note,
        )
        runtime.hud.set_state("IDLE")
        return reply

    def _resolve_session_pronouns(self, text: str) -> str:
        """Resolve natural Hinglish/English follow-up pronouns using active session context."""
        raw = (text or "").strip()
        low = re.sub(r"\s+", " ", raw.lower()).strip(" ?!.,।")
        if not low:
            return raw
        last_app = self._session_context.get("last_app", "").strip()
        if last_app and re.fullmatch(
            r"(?:usko\s+band\s+kar(?:o|\s+do)|ise\s+band\s+kar(?:o|\s+do)|close\s+(?:it|that|that\s+app)|band\s+kar\s+do)",
            low,
        ):
            return f"close {last_app}"
        last_yt = self._session_context.get("last_youtube", "").strip()
        if last_yt and re.fullmatch(
            r"(?:wahi\s+dobara\s+chalao|play\s+(?:it|that)\s+again|dobara\s+chalao)",
            low,
        ):
            return f"play {last_yt} on youtube"
        return raw

    def _record_session_context(
        self,
        skill: str,
        action: str,
        params: Dict[str, object],
        result: Dict[str, object],
        runtime: Optional[BrainRuntime] = None,
    ) -> None:
        mg = None
        if runtime is not None:
            try:
                mg = runtime.skill_context().get("memory_graph")
            except Exception:
                mg = None
        if skill == "system_skill" and action == "open_app":
            app = str(result.get("app") or params.get("app") or "").strip()
            if app and not app.startswith("http"):
                self._session_context["last_app"] = app
                if mg is not None and hasattr(mg, "record_entity"):
                    mg.record_entity("app", app)
        elif skill == "web_skill" and action == "play_youtube":
            q = str(result.get("query") or params.get("query") or "").strip()
            if q:
                self._session_context["last_youtube"] = q
                if mg is not None and hasattr(mg, "record_entity"):
                    mg.record_entity("topic", q, metadata={"source": "youtube"})
        elif skill == "files_skill" and action in {"find_user_file", "open_latest_download"}:
            p = str(result.get("path") or "").strip()
            if p:
                self._session_context["last_file"] = p
                if mg is not None and hasattr(mg, "record_entity"):
                    mg.record_entity("file", p)
        elif skill == "workspace_skill" and action in {"research_to_file", "open_recent_project"}:
            p = str(result.get("path") or "").strip()
            if p:
                self._session_context["last_file"] = p
                if mg is not None and hasattr(mg, "record_entity"):
                    mg.record_entity("file", p, metadata={"action": action})

    def _collect_live_desktop_context(self, text: str, runtime: BrainRuntime) -> str:
        """Attach active window title and safe clipboard text when user asks about 'isko'/'this'/clipboard."""
        low = (text or "").strip().lower()
        needs_clipboard = bool(
            re.search(
                r"\b(?:isko|ise|isme|is\s+error|is\s+code|is\s+text|clipboard|copied|"
                r"explain\s+this|fix\s+this|translate\s+this|summarize\s+this|rewrite\s+this|"
                r"email\s+bana|hindi\s+me\s+(?:translate|samjhao)|english\s+me\s+translate)\b",
                low,
            )
        )
        sections: List[str] = []
        if not runtime.headless or needs_clipboard:
            try:
                from core.desktop_automation import get_active_window_title, get_clipboard_text
                win_title = get_active_window_title()
                if win_title:
                    sections.append(f"Active desktop window: {win_title}")
                if needs_clipboard:
                    clip = get_clipboard_text(max_chars=2500)
                    if clip and not is_sensitive_memory(clip):
                        sections.append(f"User's copied clipboard text:\n{clip}")
            except Exception:
                pass
        return "\n".join(sections)

    def _get_pending_todo_count(self) -> int:
        try:
            import sqlite3
            db_path = self.config.data_dir / "jarvis.db"
            if not db_path.exists():
                return 0
            with sqlite3.connect(str(db_path), timeout=3.0) as conn:
                tbl = conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='todos'"
                ).fetchone()
                if not tbl:
                    return 0
                row = conn.execute("SELECT COUNT(*) FROM todos WHERE done = 0").fetchone()
                return int(row[0]) if row and row[0] is not None else 0
        except Exception:
            pass
        return 0

    def _saved_user_name(self) -> str:
        try:
            name = self.memory.get_preference("user_name")
            if name and not is_sensitive_memory(f"user_name={name}"):
                return str(name).strip()
        except Exception:
            pass
        return ""

    def _has_online_llm(self, runtime: Optional[BrainRuntime]) -> bool:
        """Return True if a cloud AI provider is configured and ready to compose live responses."""
        if runtime is None or getattr(runtime, "llm", None) is None:
            return False
        try:
            configured = self.config.configured_cloud_providers()
            if configured:
                return True
            if hasattr(runtime.llm, "configured_providers"):
                return bool(runtime.llm.configured_providers())
        except Exception:
            pass
        return False

    def compose_live_speech(
        self,
        *,
        event: str,
        context_facts: Dict[str, object],
        runtime: Optional[BrainRuntime],
        fallback: str,
    ) -> str:
        """Let JARVIS's own AI brain compose a fresh, natural spoken line for the moment (no fixed script)."""
        if not self._has_online_llm(runtime):
            return fallback
        try:
            facts_text = ", ".join(f"{k}={v}" for k, v in context_facts.items() if v not in (None, "", []))
            system_prompt = (
                "You are JARVIS — an intelligent, self-aware Iron-Man style personal AI assistant. "
                "Decide naturally what to say right now in 1 or 2 short, crisp spoken sentences in natural Hinglish/English. "
                "Never use robotic canned phrases like 'System ready. JARVIS is online.' or markdown/emojis. "
                "Sound genuinely alive, aware of the moment, and helpful."
            )
            user_prompt = f"Moment: {event}\nLive context: {facts_text}\nSpeak naturally right now:"
            resp = runtime.llm.generate(
                user_prompt,
                system=system_prompt,
                tier="fast",
                task_type="chat",
            )
            candidate = re.sub(r"\s+", " ", (resp.text or "").strip().strip('"\''))
            if resp.provider != "offline" and 6 <= len(candidate) <= 260:
                return candidate
        except Exception:
            pass
        return fallback

    def _synthesize_web_result(
        self,
        user_query: str,
        result: Dict[str, object],
        runtime: BrainRuntime,
    ) -> str:
        """Synthesize raw web_skill search/news results into a clear, accurate human answer (zero raw URL dumps)."""
        raw_output = str(result.get("output") or "").strip()
        results_list = result.get("results") if isinstance(result.get("results"), list) else []

        # Build clean factual context without ugly URLs
        facts: List[str] = []
        for item in results_list[:5]:
            if isinstance(item, dict):
                title = str(item.get("title") or "").strip()
                snippet = str(item.get("snippet") or item.get("body") or "").strip()
                snippet = re.sub(r"https?://\S+", "", snippet).strip()
                if title and snippet:
                    facts.append(f"- {title}: {snippet}")
                elif snippet:
                    facts.append(f"- {snippet}")
                elif title:
                    facts.append(f"- {title}")
        clean_raw = re.sub(r"https?://\S+", "", raw_output).strip()
        evidence = "\n".join(facts) if facts else clean_raw[:1800]

        if self._has_online_llm(runtime) and evidence:
            try:
                self._set_hud(runtime, "THINKING", "Synthesizing...")
                lang = self.persona.detect_language(user_query, self.config.voice_language_mode)
                sys_prompt = (
                    "You are JARVIS — an ultra-intelligent personal AI assistant. "
                    "Read the live web facts below, understand the exact answer to the user's question, "
                    "and explain it clearly and accurately in 2 to 4 crisp, natural spoken sentences "
                    f"in {lang} (match the user's language). "
                    "NEVER dump raw search snippets, numbered link lists, markdown bullets, or URLs. "
                    "Give a direct, human-understood answer."
                )
                user_prompt = f"User question: {user_query}\n\nLive web data:\n{evidence}\n\nDirect clear answer:"
                resp = runtime.llm.generate(
                    user_prompt,
                    system=sys_prompt,
                    tier="fast",
                    task_type="chat",
                )
                synthesized = (resp.text or "").strip()
                if resp.provider != "offline" and len(synthesized) >= 12:
                    return synthesized
            except Exception:
                pass

        # Clean offline fallback (no raw URLs or ugly formatting)
        if facts:
            top = [f.lstrip("- ").strip() for f in facts[:2]]
            return " ".join(top)
        return clean_raw or raw_output

    def build_startup_greeting(
        self,
        metrics: Optional[Dict[str, object]] = None,
        *,
        runtime: Optional[BrainRuntime] = None,
        just_provisioned: bool = False,
    ) -> str:
        """Build JARVIS's personalized, context-aware startup greeting using its live AI brain when online."""
        live_metrics = metrics
        if live_metrics is None:
            try:
                from core.proactive import collect_system_metrics
                live_metrics = collect_system_metrics()
            except Exception:
                live_metrics = None
        pending_todos = self._get_pending_todo_count()
        user_name = self._saved_user_name()
        fallback = self.persona.build_startup_greeting(
            metrics=live_metrics,
            pending_todos=pending_todos,
            user_name=user_name,
            just_provisioned=just_provisioned,
        )
        if not self._has_online_llm(runtime):
            return fallback

        now = datetime.now()
        last_topic = ""
        try:
            recent = self.memory.recent_turns(limit=2)
            for t in reversed(recent):
                if t.get("role") == "user" and t.get("content"):
                    last_topic = str(t["content"])[:90]
                    break
        except Exception:
            pass
        batt = live_metrics.get("battery_pct") if isinstance(live_metrics, dict) else None
        facts: Dict[str, object] = {
            "time": now.strftime("%I:%M %p").lstrip("0"),
            "day": now.strftime("%A"),
            "user_name": user_name or self.persona.user_title,
            "first_time_after_setup": just_provisioned,
            "battery_pct": int(round(float(batt))) if isinstance(batt, (int, float)) else None,
            "pending_todos": pending_todos if pending_todos > 0 else None,
            "last_topic": last_topic or None,
        }
        event = "first_launch_after_setup" if just_provisioned else "app_startup_greeting"
        return self.compose_live_speech(
            event=event,
            context_facts=facts,
            runtime=runtime,
            fallback=fallback,
        )

    def _try_social_turn(self, text: str, runtime: BrainRuntime, *, allow_online_defer: bool = True) -> Optional[str]:
        low = (text or "").strip().lower()
        if not low or has_negation(low):
            return None
        # When an online AI provider is configured, let JARVIS's own AI brain respond naturally
        # instead of short-circuiting with fixed offline templates.
        if allow_online_defer and self._has_online_llm(runtime):
            return None
        metrics = None
        if any(tok in low for tok in ("morning", "gm", "suprabhat")):
            try:
                from core.proactive import collect_system_metrics
                metrics = collect_system_metrics()
            except Exception:
                metrics = None
        return self.persona.handle_social_turn(
            text,
            metrics=metrics,
            pending_todos=self._get_pending_todo_count(),
            user_name=self._saved_user_name(),
        )

    def _auto_learn_personal_facts(self, text: str) -> str:
        """Quietly learn natural non-sensitive user facts (name, city, favorites) without needing 'remember:'."""
        raw = (text or "").strip()
        if not raw or len(raw) > 180 or is_sensitive_memory(raw) or has_negation(raw):
            return ""
        # Name introduction
        m_name = re.fullmatch(
            r"(?:mera\s+naam|my\s+name\s+is|call\s+me|mujhe\s+bulao)\s+([A-Za-z][A-Za-z\s]{1,28}?)(?:\s+hai)?[.!?।]*",
            raw,
            flags=re.IGNORECASE,
        )
        if m_name:
            name = " ".join(m_name.group(1).strip().split()).title()
            if name and not is_sensitive_memory(f"user_name={name}"):
                self.memory.set_preference("user_name", name)
                self.persona.user_title = name
                return f"Nice to meet you {name}! Ab main aapko {name} bolke yaad rakhunga."

        # City / location
        m_city = re.fullmatch(
            r"(?:main|mai|i)\s+(?:live\s+in|am\s+from|stay\s+in)\s+([A-Za-z][A-Za-z\s]{1,32}?)[.!?।]*",
            raw,
            flags=re.IGNORECASE,
        )
        if not m_city:
            m_city = re.fullmatch(
                r"(?:main|mai)\s+([A-Za-z][A-Za-z\s]{1,32}?)\s+(?:me|mein)\s+rehta\s+(?:hoon|hu)[.!?।]*",
                raw,
                flags=re.IGNORECASE,
            )
        if not m_city:
            m_city = re.fullmatch(
                r"(?:my\s+city\s+is|meri\s+city)\s+([A-Za-z][A-Za-z\s]{1,32}?)(?:\s+hai)?[.!?।]*",
                raw,
                flags=re.IGNORECASE,
            )
        if m_city:
            city = " ".join(m_city.group(1).strip().split()).title()
            if city and not is_sensitive_memory(f"city={city}"):
                self.memory.set_preference("city", city)
                title = self._saved_user_name() or self.persona.user_title
                return f"Yaad rakh liya {title}! Ab {city} ka weather aur local updates automatically check kar lunga."

        # Favorite / preference
        m_fav = re.fullmatch(
            r"(?:my\s+favorite|mera\s+favorite)\s+([A-Za-z0-9_]{2,24})\s+(?:is|hai)\s+([A-Za-z0-9_\s.+-]{2,40})[.!?।]*",
            raw,
            flags=re.IGNORECASE,
        )
        if m_fav:
            key = f"favorite_{m_fav.group(1).strip().lower()}"
            val = m_fav.group(2).strip()
            if not is_sensitive_memory(f"{key}={val}"):
                self.memory.set_preference(key, val)
                title = self._saved_user_name() or self.persona.user_title
                return f"Samajh gaya {title}, yaad rakh liya: aapka favorite {m_fav.group(1).strip()} {val} hai."
        return ""

    def _split_multi_commands(self, text: str) -> List[str]:
        """Safely split a single sentence into chained commands when every part is an instant reflex/social turn."""
        raw = (text or "").strip()
        low = raw.lower()
        if not raw or len(raw) > 220 or has_negation(low):
            return []
        if re.search(r"\b(?:and then|aur phir|step by step|research and|analyze and)\b", low):
            return []
        if not re.search(r"(?:,|\s+(?:and|aur)\s+)", low):
            return []
        parts = [p.strip(" ,.!?;") for p in re.split(r"\s*(?:,|\b(?:and|aur)\b)\s*", raw, flags=re.IGNORECASE) if p.strip(" ,.!?;")]
        if len(parts) < 2 or len(parts) > 4:
            return []
        for part in parts:
            is_social = self.persona.handle_social_turn(part) is not None
            is_reflex = self.reflex.match(part) is not None
            if not (is_social or is_reflex):
                return []
        return parts

    @staticmethod
    def _needs_live_web_check(text: str) -> bool:
        """Detect questions needing real-time online facts (news, prices, scores, current events)."""
        low = (text or "").strip().lower()
        if not low:
            return False
        if re.search(r"\b(?:offline|local only|bina internet|without internet)\b", low):
            return False
        return bool(
            re.search(
                r"\b(?:latest\s+news|today(?:'s)?\s+news|aaj\s+ki\s+(?:news|khabar)|live\s+score|match\s+score|"
                r"ipl\s+score|cricket\s+score|bitcoin\s+price|btc\s+price|gold\s+price|gold\s+rate|"
                r"stock\s+price|share\s+price|who\s+is\s+the\s+current|current\s+price|latest\s+update|"
                r"search\s+online|google\s+karo|web\s+search|khabar\s+batao)\b",
                low,
            )
        )

    @staticmethod
    def _build_tool_catalog_prompt(skills_loader: Any) -> str:
        """Build a compact, token-efficient catalog of enabled skills for tool-augmented LLM turns."""
        if skills_loader is None or not hasattr(skills_loader, "list_skills"):
            return ""
        items = [s for s in skills_loader.list_skills() if s.get("enabled", True)]
        if not items:
            return ""
        lines = [
            "Available live tools (use ONLY when real-time data, math, todos, files, or actions are needed; "
            'otherwise answer directly in plain text):',
        ]
        for s in items[:12]:
            name = str(s.get("name") or "")
            actions = ", ".join(str(a) for a in (s.get("actions") or [])[:6])
            if name and actions:
                lines.append(f"- {name}: {actions}")
        lines.append(
            'To call one tool, respond ONLY with JSON: {"tool_call": {"skill": "<skill>", "action": "<action>", "params": {...}}}\n'
            'To call multiple independent tools in parallel (faster), respond ONLY with JSON: '
            '{"tool_calls": [{"skill": "<skill>", "action": "<action>", "params": {...}}]}'
        )
        return "\n".join(lines)

    @staticmethod
    def _parse_tool_call(text: str) -> Optional[Dict[str, object]]:
        """Extract a single structured tool_call JSON payload if the model emitted one."""
        calls = Brain._parse_tool_calls(text)
        return calls[0] if calls else None

    @staticmethod
    def _parse_tool_calls(text: str) -> List[Dict[str, object]]:
        """Extract one or more structured tool_call/tool_calls JSON payloads (max 4)."""
        raw = (text or "").strip()
        if not raw or ("tool_call" not in raw):
            return []
        candidate = raw
        if candidate.startswith("```"):
            m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", candidate, flags=re.DOTALL)
            if m:
                candidate = m.group(1)
        if not candidate.startswith("{"):
            return []
        try:
            data = json.loads(candidate)
        except (json.JSONDecodeError, ValueError, TypeError):
            return []
        if not isinstance(data, dict):
            return []
        raw_list: List[object] = []
        if isinstance(data.get("tool_calls"), list):
            raw_list = data["tool_calls"][:4]
        elif isinstance(data.get("tool_call"), dict):
            raw_list = [data["tool_call"]]
        out: List[Dict[str, object]] = []
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            skill = str(item.get("skill") or "").strip()
            action = str(item.get("action") or "").strip()
            params = item.get("params") if isinstance(item.get("params"), dict) else {}
            if skill and action:
                out.append({"skill": skill, "action": action, "params": params})
        return out

    def _run_llm_with_tools(
        self,
        *,
        runtime: BrainRuntime,
        user_prompt: str,
        system_prompt: str,
        tier: str,
        task_type: str,
        max_hops: int = 3,
        on_stream_sentence: Optional[Callable[[str], None]] = None,
    ) -> tuple[str, bool, str]:
        """Run bounded ReAct tool loop with parallel batching and optional first-sentence streaming."""
        prompt = user_prompt
        seen_calls: set[str] = set()
        last_err = ""
        for _hop in range(max(1, int(max_hops)) + 1):
            if on_stream_sentence is not None and hasattr(runtime.llm, "generate_stream"):
                llm_response = runtime.llm.generate_stream(
                    prompt,
                    system=system_prompt,
                    tier=tier,
                    task_type=task_type,
                    on_sentence=on_stream_sentence,
                )
            else:
                llm_response = runtime.llm.generate(
                    prompt,
                    system=system_prompt,
                    tier=tier,
                    task_type=task_type,
                )
            text = llm_response.text
            if llm_response.error:
                last_err = llm_response.error
            if llm_response.provider == "offline" or not text.strip():
                return (text, False, last_err)

            calls = self._parse_tool_calls(text)
            if not calls or _hop >= max_hops:
                return (text, True, last_err)

            # Deduplicate before execution and run independent calls concurrently
            to_run: List[tuple[int, str, str, Dict[str, object]]] = []
            observations: Dict[int, str] = {}
            for idx, tc in enumerate(calls):
                skill = str(tc["skill"])
                action = str(tc["action"])
                params = dict(tc["params"]) if isinstance(tc.get("params"), dict) else {}
                fp = f"{skill}.{action}:{json.dumps(params, sort_keys=True, default=str)}"
                if fp in seen_calls:
                    observations[idx] = f"[{skill}.{action}] Duplicate tool call blocked. Provide your final answer now."
                else:
                    seen_calls.add(fp)
                    to_run.append((idx, skill, action, params))

            def _exec_tool(entry: tuple[int, str, str, Dict[str, object]]) -> tuple[int, str]:
                idx_i, sk, act, prm = entry
                param_text = " ".join(str(v) for v in prm.values() if v is not None)
                if param_text:
                    verdict = classify_command(param_text)
                    if not verdict.allowed:
                        return idx_i, f"[{sk}.{act}]: Blocked by safety policy ({'; '.join(verdict.reasons)})"
                self._set_hud(runtime, "THINKING", self._skill_hud_label(sk, act))
                res = runtime.skills.execute(sk, act, prm, context=runtime.skill_context())
                if res.get("ok"):
                    obs = str(res.get("output") or res.get("analysis") or res)[:1200]
                else:
                    obs = f"Tool error: {res.get('error', 'unknown error')}"
                return idx_i, f"[{sk}.{act}]: {obs}"

            if len(to_run) > 1:
                with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(to_run))) as pool:
                    for idx_i, obs_line in pool.map(_exec_tool, to_run):
                        observations[idx_i] = obs_line
            elif len(to_run) == 1:
                idx_i, obs_line = _exec_tool(to_run[0])
                observations[idx_i] = obs_line

            self._set_hud(runtime, "THINKING", "Thinking...")
            ordered_obs = "\n".join(observations[i] for i in sorted(observations))
            prompt = (
                f"{prompt}\n\n[Tool observations]:\n{ordered_obs}\n\n"
                "Now give a clear, direct final answer to the user (or call another tool if strictly necessary)."
            )
        return ("", False, last_err)

    @staticmethod
    def _is_autopilot_goal(text: str) -> bool:
        """Detect multi-step UI / desktop computer-control instructions for AutonomousAgentLoop."""
        low = (text or "").strip().lower()
        if not low or has_negation(low):
            return False
        if re.search(r"\b(?:autonomously|khud\s+se|auto\s+control|apne\s+aap\s+karo)\b", low):
            return True
        # Natural Hinglish/English multi-step UI control (no magic trigger phrase needed)
        ui_multi_patterns = (
            r"\b(?:chrome|browser|edge|vs\s*code|vscode|notepad|whatsapp|excel|word|spotify|terminal)\s+(?:me|mein|par)\s+jaakar\b",
            r"\b(?:screen|window|app)\s+(?:par|pe|me|mein)\s+.{2,50}\b(?:click|type|dabao|likho|press|select)\b",
            r"\b(?:kholo|open|launch)\s+.{1,40}\b(?:aur|and|phir|then)\s+.{1,60}\b(?:click|type|likho|bhejo|send|submit|press|search|fix|save)\b",
            r"\b[a-z0-9\s]{2,30}\b(?:kholo|khol\s+kar|open\s+kar(?:o|ke))\s+(?:aur|phir|and|then)\s+.{1,60}\b(?:click|type|likho|bhejo|send|submit|press|search|fix|save)\b",
            r"\b(?:vs\s*code|vscode|terminal|screen|window|browser|app|code)\s+(?:me|mein|par|pe)\s+.{0,40}\b(?:error|bug|issue)\s+(?:dekho|check\s+karo|dhundo)\s+(?:aur|and|phir)\s+(?:fix|solve|thik)\b",
            r"\b(?:button|tab|field|box|input|menu|bar)\s+(?:par|pe|me|mein)\s+(?:click|type|likho|dabao)\b",
            r"\b(?:click|press)\s+(?:the\s+|on\s+)?[a-z0-9\s]{1,30}\b(?:button|tab|icon|link|menu|bar)\b",
        )
        return any(re.search(pat, low) for pat in ui_multi_patterns)

    @staticmethod
    def _show_holo_toast(runtime: BrainRuntime, text: str) -> None:
        """Display a brief auto-fading Iron-Man holographic mini-card next to the orb when GUI is active."""
        if getattr(runtime, "headless", False):
            return
        hud = getattr(runtime, "hud", None)
        if hud is None or not hasattr(hud, "show_toast"):
            return
        clean = re.sub(r"\s+", " ", (text or "").strip())
        if not clean:
            return
        try:
            hud.show_toast(clean[:260])
        except Exception:
            pass

    @staticmethod
    def _set_hud(runtime: BrainRuntime, state: str, label: str = "") -> None:
        """Safely update the floating HUD state and live status label."""
        hud = getattr(runtime, "hud", None)
        if hud is None:
            return
        try:
            hud.set_state(state, label=label)
        except TypeError:
            # Backward-compatible with test stubs whose set_state accepts only (state)
            hud.set_state(state)
        except Exception:
            pass

    @staticmethod
    def _skill_hud_label(skill: str, action: str = "") -> str:
        """Map a skill/action pair to a concise real-time HUD wing label."""
        sk = (skill or "").lower()
        act = (action or "").lower()
        if sk == "web_skill":
            if "weather" in act:
                return "Weather..."
            return "Checking Web..."
        if sk == "vision_skill":
            return "Scanning Screen..."
        if sk == "files_skill":
            return "Searching Files..."
        if sk == "system_skill":
            if "open" in act:
                return "Opening App..."
            return "Controlling PC..."
        if sk == "timer_skill":
            return "Setting Timer..."
        if sk == "rag_skill":
            return "Reading Docs..."
        if sk == "developer_skill":
            return "Checking Code..."
        if sk == "workflow_skill":
            return "Running Flow..."
        if sk == "workspace_skill":
            if "morning" in act:
                return "Morning Brief..."
            if "research" in act:
                return "Researching..."
            if "git" in act:
                return "Checking Git..."
            return "Workspace..."
        return "Working..."
