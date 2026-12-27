"""Tests for Brain.diagnose_and_decide() problem-solving engine."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from config import JarvisConfig
from core.brain import Brain
from core.memory import MemoryEngine
from core.reflex import ReflexEngine


class TestReasoningRecovery(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        cfg = JarvisConfig.from_env(base_dir=base, load_env=False)
        mem = MemoryEngine(base / "data" / "jarvis.db", base / "data" / "learned.json")
        self.brain = Brain(cfg, mem, ReflexEngine())

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_offline_root_cause_classification(self) -> None:
        p1 = self.brain.diagnose_and_decide("HTTP 429 rate limit exceeded")
        self.assertEqual(p1["cause"], "network_or_provider")
        self.assertTrue(p1["can_auto_recover"])

        p2 = self.brain.diagnose_and_decide("ModuleNotFoundError: No module named 'foo'")
        self.assertEqual(p2["cause"], "missing_dependency")
        self.assertTrue(p2["can_auto_recover"])

        p3 = self.brain.diagnose_and_decide("Permission denied: blocked immutable file")
        self.assertEqual(p3["cause"], "permission_or_safety")
        self.assertFalse(p3["can_auto_recover"])

        p4 = self.brain.diagnose_and_decide("Traceback: AttributeError in demo.py")
        self.assertEqual(p4["cause"], "code_bug")

        p5 = self.brain.diagnose_and_decide("Microphone unplugged")
        self.assertEqual(p5["cause"], "hardware_or_input")

    def test_online_reasoning_llm_structured_decision(self) -> None:
        fake_llm = MagicMock()
        fake_llm.generate.return_value = SimpleNamespace(
            provider="gemini",
            text='{"cause":"timeout","next_action":"Retry via Groq","can_auto_recover":true,"user_message":"Groq par switch kar raha hoon."}',
        )
        res = self.brain.diagnose_and_decide("Request timed out", context="cerebras", llm=fake_llm)
        self.assertEqual(res["source"], "gemini")
        self.assertEqual(res["next_action"], "Retry via Groq")
        self.assertTrue(res["can_auto_recover"])


if __name__ == "__main__":
    unittest.main()
