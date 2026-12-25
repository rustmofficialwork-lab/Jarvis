"""Smart Brain Router: selects Reflex / Skill / RAG / Swarm / Builder / LLM + adaptive tone."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List

from config import JarvisConfig
from core.memory import MemoryEngine
from core.reflex import ReflexEngine, ReflexMatch


@dataclass
class RouteDecision:
    route: str  # "reflex" | "skill" | "rag" | "builder" | "swarm" | "llm" | "core"
    tone: str   # "crisp" | "professional" | "casual_witty"
    tier: str   # "fast" | "pro"
    reflex_match: ReflexMatch | None = None
    reason: str = ""


class Brain:
    def __init__(self, config: JarvisConfig, memory: MemoryEngine, reflex: ReflexEngine, mcp_bridge=None):
        self.config = config
        self.memory = memory
        self.reflex = reflex
        self.mcp_bridge = mcp_bridge

    def register_mcp_tools(self, mcp_bridge=None, agent_name: str = "brain") -> list[dict]:
        """Return only tools the MCP policy authorizes for this agent."""
        bridge = mcp_bridge or self.mcp_bridge
        if bridge is None or not getattr(bridge, "enabled", False):
            return []
        return bridge.get_agent_tool_schemas(agent_name=agent_name)

    def get_mcp_status(self) -> dict:
        if self.mcp_bridge is None:
            return {"enabled": False, "servers": {}, "offline": True}
        return self.mcp_bridge.get_status()

    def invoke_mcp_tool(self, qualified_name: str, arguments: dict | None = None,
                        agent_name: str = "brain", confirmed: bool = False) -> dict:
        if self.mcp_bridge is None:
            return {"ok": False, "error": "MCP is unavailable or disabled."}
        return self.mcp_bridge.call_tool(
            qualified_name, arguments, agent_name=agent_name, confirmed=confirmed
        )

    def select_tone(self, text: str) -> str:
        mode = self.config.tone_mode
        if mode in {"crisp", "professional", "casual_witty"}:
            return mode
        low = text.lower()
        if re.search(r"\b(?:urgent|fast|jaldi|quick|error|crash|fix|debug)\b", low):
            return "crisp"
        if re.search(r"\b(?:email|resume|formal|report|proposal|client)\b", low):
            return "professional"
        return "casual_witty"

    def build_system_prompt(self, tone: str, rag_context: str = "", episode_context: str = "") -> str:
        tone_guide = {
            "crisp": "Be ultra-concise, direct, and action-focused. Zero fluff.",
            "professional": "Be polished, clear, structured, and formal.",
            "casual_witty": "Be warm, sharp, and subtly witty like a calm futuristic AI butler (mirror Hindi/English/Hinglish).",
        }.get(tone, "Be helpful and concise.")

        parts = [
            f"You are JARVIS v4, a self-healing, voice-first multi-agent assistant addressing the user as {self.config.user_title}.",
            tone_guide,
            "Never claim you edited immutable core safety files (core/safety.py or core/supervisor.py).",
        ]
        prefs = self.memory.all_preferences()
        if prefs:
            top = "; ".join(f"{k}={v}" for k, v in list(prefs.items())[:8])
            parts.append(f"User preferences: {top}")
        if rag_context:
            parts.append(f"Local knowledge context:\n{rag_context[:1500]}")
        if episode_context:
            parts.append(f"Relevant past experiences/corrections:\n{episode_context[:900]}")
        return "\n".join(parts)

    def route(self, text: str) -> RouteDecision:
        clean = (text or "").strip()
        low = clean.lower()
        tone = self.select_tone(clean)

        rx = self.reflex.match(clean)
        if rx:
            if rx.skill == "_core":
                route = "builder" if rx.action == "build_project" else "core"
                return RouteDecision(route=route, tone=tone, tier="pro" if route == "builder" else "fast", reflex_match=rx, reason=f"core:{rx.action}")
            if rx.skill == "_learned":
                return RouteDecision(route="reflex", tone=tone, tier="fast", reflex_match=rx, reason="learned_reflex")
            if rx.skill == "rag_skill":
                return RouteDecision(route="rag", tone=tone, tier="fast", reflex_match=rx, reason="knowledge_search")
            return RouteDecision(route="reflex", tone=tone, tier="fast", reflex_match=rx, reason=f"reflex:{rx.skill}.{rx.action}")

        # Multi-step / complex tasks -> 4-Agent Swarm
        swarm_re = re.compile(r"\b(?:and then|aur phir|step by step|research and|analyze and)\b|^(?:plan|audit)\s+")
        if swarm_re.search(low) or len(re.findall(r"\b(?:and|aur)\b", low)) >= 2:
            return RouteDecision(route="swarm", tone=tone, tier="pro", reason="multi_step_task")

        # Hard reasoning/coding -> pro tier LLM
        pro_re = re.compile(r"\b(?:code|coding|bug|debug|error|traceback|architect|architecture|design|explain|algorithm|sql|script)\b")
        tier = "pro" if pro_re.search(low) else "fast"
        return RouteDecision(route="llm", tone=tone, tier=tier, reason="direct_llm")

    @staticmethod
    def format_episodes(episodes: List[Dict[str, object]]) -> str:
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
