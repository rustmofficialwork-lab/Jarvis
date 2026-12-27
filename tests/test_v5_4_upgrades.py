"""Automated tests for JARVIS v5.4.0 upgrades (no zip generated yet)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from config import JarvisConfig
from core.agents import AgentStep, MultiAgentSwarm
from core.evolution import SelfEvolutionEngine
from core.llm_clients import LLMRouter
from core.rag import LocalRAG
from core.reflex import ReflexEngine
from core.self_healing import SelfHealingEngine
from core.skills_loader import SkillsLoader
from core.time_machine import TimeMachine
from core.voice import VoiceEngine, split_sentences


class TestV54Upgrades(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.cfg = JarvisConfig.from_env(base_dir=self.base, load_env=False)
        self.cfg.voice_enabled = True
        self.tm = TimeMachine(self.cfg.snapshots_dir)
        self.llm = LLMRouter(self.cfg)
        self.skills = SkillsLoader(self.cfg.base_dir, self.cfg.skills_dir, self.cfg.drafts_dir, self.cfg.logs_dir)
        self.healer = SelfHealingEngine(
            self.base, self.cfg.data_dir, self.cfg.sandbox_dir, self.cfg.logs_dir, self.tm, self.llm
        )
        self.evo = SelfEvolutionEngine(
            self.base, self.cfg.data_dir, self.cfg.drafts_dir, self.cfg.sandbox_dir,
            self.cfg.logs_dir, self.tm, self.healer, self.llm
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_streaming_voice_sentence_chunking_and_interrupt(self) -> None:
        text = "Namaste Boss! Main ready hoon. Batao aaj kya karna hai? Sab systems active hain."
        chunks = split_sentences(text, max_chunk_chars=60)
        self.assertGreaterEqual(len(chunks), 3)

        voice = VoiceEngine(self.cfg)
        spoken_chunks = []

        def fake_speak(chunk: str, blocking: bool = True) -> None:
            spoken_chunks.append(chunk)
            if len(spoken_chunks) == 1:
                voice._stop_event.set()  # Simulate user barge-in after first sentence

        with patch.object(voice, "speak", side_effect=fake_speak):
            count = voice.speak_stream(text, max_chunk_chars=60)
        self.assertEqual(count, 1)
        self.assertEqual(len(spoken_chunks), 1)

    def test_test_first_self_healing_requires_repro_fail_then_pass(self) -> None:
        target = self.base / "skills" / "calc_bug.py"
        target.write_text("def mul(a, b):\n    return a + b\n", encoding="utf-8")
        pid = self.evo.propose_upgrade("Fix mul", kind="patch", target_file=target)["proposal"]["id"]

        # Repro that already passes should abort safely
        passing_repro = "assert True\n"
        res_abort = self.evo.approve_and_apply(
            pid, confirmed=True, patch_generator=lambda _s, _e: "def mul(a, b):\n    return a * b\n",
            repro_test_code=passing_repro,
        )
        self.assertFalse(res_abort["ok"])
        self.assertIn("already passed", res_abort["note"])

        # Real failing->passing repro succeeds
        real_repro = (
            f"import sys\nsys.path.insert(0, r'{target.parent}')\n"
            "import calc_bug\nassert calc_bug.mul(3, 4) == 12\n"
        )
        pid2 = self.evo.propose_upgrade("Fix mul properly", kind="patch", target_file=target)["proposal"]["id"]
        res_ok = self.evo.approve_and_apply(
            pid2, confirmed=True, patch_generator=lambda _s, _e: "def mul(a, b):\n    return a * b\n",
            repro_test_code=real_repro,
        )
        self.assertTrue(res_ok["ok"])
        self.assertIn("return a * b", target.read_text(encoding="utf-8"))

    def test_hybrid_rag_phrase_boost_and_citation(self) -> None:
        kb = self.cfg.knowledge_dir
        (kb / "notes_a.txt").write_text("Jarvis uses routing for fast answers and local tools.", encoding="utf-8")
        (kb / "notes_b.txt").write_text("Exact guide for error code 429 retry policy in Jarvis.", encoding="utf-8")
        rag = LocalRAG(kb)
        rag.index()
        hits = rag.search("error code 429", top_k=2)
        self.assertTrue(hits)
        self.assertEqual(hits[0]["source"], "notes_b.txt")
        self.assertEqual(hits[0]["citation"], "notes_b.txt#chunk-0")

    def test_reflex_evolution_and_telemetry_triggers(self) -> None:
        rx = ReflexEngine()
        self.assertEqual(rx.match("khud ko audit karo").action, "evolution_audit")
        self.assertEqual(rx.match("pending upgrades").action, "evolution_proposals")
        self.assertEqual(rx.match("provider telemetry").action, "provider_telemetry")

    def test_swarm_verified_loop_fallback_and_safety_stop(self) -> None:
        swarm = MultiAgentSwarm(self.llm, self.skills)
        primary = AgentStep(id=1, description="try primary")
        fallback = AgentStep(id=2, description="try fallback")

        def fake_exec(step: AgentStep, context=None):
            if step.id == 1:
                return {"ok": False, "error": "primary failed"}
            return {"ok": True, "output": "fallback succeeded"}

        with patch.object(swarm.operator, "execute", side_effect=fake_exec):
            out = swarm.run_verified_loop(primary, fallback_steps=[fallback])
        self.assertTrue(out["ok"])
        self.assertTrue(out["verified"])
        self.assertTrue(out["used_fallback"])
        self.assertEqual(len(out["attempts"]), 2)

        def confirm_exec(step: AgentStep, context=None):
            return {"ok": False, "needs_confirmation": True, "error": "confirm first"}

        with patch.object(swarm.operator, "execute", side_effect=confirm_exec):
            out2 = swarm.run_verified_loop(primary, fallback_steps=[fallback])
        self.assertFalse(out2["ok"])
        self.assertTrue(out2["needs_confirmation"])
        self.assertEqual(len(out2["attempts"]), 1)


if __name__ == "__main__":
    unittest.main()
