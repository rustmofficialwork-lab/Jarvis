"""Automated tests for JARVIS v5.1.0 upgrades."""
from __future__ import annotations

import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from config import JarvisConfig, load_version_info
from core.agents import AgentStep, DiagnosticsAgent, MultiAgentSwarm, ResearchAgent
from core.brain import Brain
from core.llm_clients import LLMRouter, PRIMARY_CLOUD_PROVIDERS
from core.memory import MemoryEngine
from core.reflex import ReflexEngine
from core.skills_loader import SkillsLoader


class TestV51Upgrades(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.cfg = JarvisConfig.from_env(base_dir=self.base, load_env=False)
        self.cfg.version = "5.5.0"
        self.memory = MemoryEngine(
            db_path=self.base / "data" / "jarvis.db",
            learned_reflexes_path=self.base / "data" / "learned_reflexes.json",
        )
        self.reflex = ReflexEngine(learned_reflexes_path=self.base / "data" / "learned_reflexes.json")
        self.brain = Brain(self.cfg, self.memory, self.reflex)
        self.llm = LLMRouter(self.cfg)
        self.skills = SkillsLoader(self.cfg.base_dir, self.cfg.skills_dir, self.cfg.drafts_dir, self.cfg.logs_dir)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_version_alignment_and_dynamic_prompt(self) -> None:
        ver = load_version_info(Path(__file__).resolve().parent.parent)
        self.assertEqual(ver["version"], "5.5.0")
        prompt = self.brain.build_system_prompt(tone="crisp")
        self.assertIn("JARVIS v5.5.0", prompt)
        self.assertNotIn("JARVIS v4", prompt)
        self.assertEqual(self.cfg.ollama_model, "qwen2.5:1.5b")
        self.assertEqual(
            PRIMARY_CLOUD_PROVIDERS,
            ("cerebras", "groq", "gemini", "openrouter", "nvidia"),
        )

    def test_llm_classify_request_all_categories(self) -> None:
        self.assertEqual(LLMRouter.classify_request("Write a Python script to parse JSON"), "coding")
        self.assertEqual(LLMRouter.classify_request("Research latest AI news online"), "research")
        self.assertEqual(LLMRouter.classify_request("Run command via MCP tool"), "tool_execution")
        self.assertEqual(LLMRouter.classify_request("Explain architecture trade-offs", tier="pro"), "reasoning")
        self.assertEqual(LLMRouter.classify_request("Answer offline without internet"), "local_offline")
        self.assertEqual(LLMRouter.classify_request("Hello, how are you?"), "simple")

    def test_llm_provider_order_and_telemetry(self) -> None:
        self.cfg.cerebras_api_key = "test-c"
        self.cfg.groq_api_key = "test-g"
        self.cfg.gemini_api_key = "test-gem"
        # Simulate measured latency: groq faster than cerebras for simple tasks
        self.llm._record_telemetry("cerebras", ok=True, latency_ms=420.0)
        self.llm._record_telemetry("groq", ok=True, latency_ms=110.0)
        self.llm._record_telemetry("gemini", ok=False, error="Rate limit (HTTP 429)")

        simple_order = self.llm.select_provider_order("simple")
        self.assertEqual(simple_order[0], "groq")
        coding_order = self.llm.select_provider_order("coding")
        self.assertEqual(coding_order[0], "gemini")
        offline_order = self.llm.select_provider_order("local_offline")
        self.assertEqual(offline_order, ["ollama", "offline"])

        status = self.llm.get_provider_status()
        self.assertEqual(status["groq"]["success_count"], 1)
        self.assertEqual(status["groq"]["latency_ms"], 110.0)
        self.assertEqual(status["gemini"]["failure_count"], 1)
        self.assertEqual(status["gemini"]["consecutive_failures"], 1)
        self.assertIn("429", status["gemini"]["last_error"])

    def test_llm_response_validation_and_adaptive_timeout(self) -> None:
        self.assertFalse(LLMRouter._validate_response(""))
        self.assertFalse(LLMRouter._validate_response("   \n  "))
        self.assertTrue(LLMRouter._validate_response("Valid answer"))
        self.assertEqual(self.llm._task_timeout("simple", "cerebras"), 8)
        self.assertEqual(self.llm._task_timeout("coding", "gemini"), 15)
        self.assertGreaterEqual(self.llm._task_timeout("simple", "ollama"), 10)

    def test_brain_intent_classification_multilingual(self) -> None:
        self.assertEqual(Brain.classify_intent("delete all temp files")[0], "permission")
        self.assertEqual(Brain.classify_intent("purani file डिलीट करो")[0], "permission")
        self.assertEqual(Brain.classify_intent("research and then summarize")[0], "multi_step")
        self.assertEqual(Brain.classify_intent("python latest news खोजो")[0], "search")
        self.assertEqual(Brain.classify_intent("open calculator")[0], "execute")
        self.assertEqual(Brain.classify_intent("chrome खोलो")[0], "execute")

        decision = self.brain.route("Write Python debug script")
        self.assertEqual(decision.task_type, "coding")
        self.assertEqual(decision.tier, "pro")
        self.assertTrue(0.0 < decision.confidence <= 1.0)

        self.assertTrue(Brain.detect_uncertainty("I'm not sure about the latest version."))
        self.assertFalse(Brain.detect_uncertainty("2 + 2 equals 4."))

    def test_swarm_research_diagnostics_and_timeout(self) -> None:
        swarm = MultiAgentSwarm(self.llm, self.skills)
        res = swarm.researcher.research("test topic")
        self.assertFalse(res["ok"])
        self.assertEqual(res["agent"], "research")

        diag = swarm.diagnostics.run_check()
        self.assertTrue(diag["ok"])
        self.assertEqual(diag["agent"], "diagnostics")
        self.assertIn("Diagnostics OK", diag["output"])

        def slow_execute(step: AgentStep, context=None):
            time.sleep(0.3)
            return {"ok": True, "output": "done"}

        with patch.object(swarm.planner, "plan", return_value=[AgentStep(id=1, description="slow step")]):
            with patch.object(swarm.operator, "execute", side_effect=slow_execute):
                out = swarm.run("slow test", max_retries=2, step_timeout_sec=0.05)
                self.assertFalse(out["ok"])
                self.assertTrue(out["steps"][0].get("timed_out"))
                self.assertIn("exceeded", out["steps"][0]["output"])

    def test_memory_dedupe_delete_and_expiration(self) -> None:
        # Duplicate detection
        id1 = self.memory.record_episode("open notepad", "reflex", "Opened", True)
        id2 = self.memory.record_episode("open notepad", "reflex", "Opened", True)
        self.assertEqual(id1, id2)

        # Listing & deletion
        eps = self.memory.list_episodes(limit=10)
        self.assertEqual(len(eps), 1)
        self.assertTrue(self.memory.delete_episode(id1))
        self.assertEqual(len(self.memory.list_episodes(limit=10)), 0)

        # Preference deletion
        self.memory.set_preference("theme", "cyan")
        self.assertEqual(self.memory.get_preference("theme"), "cyan")
        self.assertTrue(self.memory.delete_preference("theme"))
        self.assertIsNone(self.memory.get_preference("theme"))

        # Short-term clearing
        self.memory.add_turn("user", "hello")
        self.assertEqual(self.memory.clear_short_term(), 1)
        self.assertEqual(len(self.memory.recent_turns()), 0)

        # Expiration pruning preserves user_correction
        old_ts = time.time() - (120 * 86400)
        with sqlite3.connect(str(self.memory.db_path)) as conn:
            conn.execute(
                "INSERT INTO episodic (command, route, outcome, success, error_text, fix_note, correction, created_at) "
                "VALUES (?, ?, ?, ?, '', '', '', ?)",
                ("old cmd", "llm", "old out", 1, old_ts),
            )
            conn.execute(
                "INSERT INTO episodic (command, route, outcome, success, error_text, fix_note, correction, created_at) "
                "VALUES (?, ?, ?, ?, '', '', ?, ?)",
                ("corrected cmd", "user_correction", "Corrected", 1, "keep me", old_ts),
            )
            conn.commit()
        pruned = self.memory.prune_expired(max_age_days=90)
        self.assertEqual(pruned["deleted_episodes"], 1)
        remaining = self.memory.list_episodes(limit=10)
        self.assertEqual(len(remaining), 1)
        self.assertEqual(remaining[0]["route"], "user_correction")


if __name__ == "__main__":
    unittest.main()
