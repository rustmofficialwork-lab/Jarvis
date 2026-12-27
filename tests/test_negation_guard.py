"""Regression tests for English/Hinglish/Hindi negation guard and Rule #3 depth."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from config import JarvisConfig
from core.brain import Brain
from core.memory import MemoryEngine
from core.reflex import ReflexEngine, extract_negation_and_contrast, has_negation


class TestNegationGuard(unittest.TestCase):
    def setUp(self) -> None:
        self.rx = ReflexEngine()

    def test_negated_commands_never_trigger_blind_reflex(self) -> None:
        negated = [
            "chrome mat kholo",
            "volume mute mat karo",
            "don't open chrome",
            "do not mute volume",
            "file delete mat karo",
            "chrome मत खोलो",
            "notepad नहीं खोलो",
            "never organize downloads",
        ]
        for cmd in negated:
            with self.subTest(cmd=cmd):
                self.assertTrue(has_negation(cmd))
                self.assertIsNone(self.rx.match(cmd))

    def test_positive_commands_and_stop_still_work(self) -> None:
        self.assertFalse(has_negation("open chrome"))
        self.assertEqual(self.rx.match("open chrome").action, "open_app")
        self.assertEqual(self.rx.match("chrome kholo").action, "open_app")
        self.assertFalse(has_negation("stop speaking"))
        self.assertFalse(has_negation("cancel timer"))

    def test_contrast_extraction_and_brain_intent(self) -> None:
        info = extract_negation_and_contrast("chrome mat kholo, notepad kholo")
        self.assertTrue(info["has_negation"])
        self.assertEqual(info["negated_clauses"], ["chrome mat kholo"])
        self.assertEqual(info["positive_clause"], "notepad kholo")

        self.assertEqual(Brain.classify_intent("chrome mat kholo")[0], "answer")
        self.assertEqual(Brain.classify_intent("chrome mat kholo, notepad kholo")[0], "multi_step")

    def test_rule3_depth_and_negation_in_system_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cfg = JarvisConfig.from_env(base_dir=base, load_env=False)
            mem = MemoryEngine(base / "data" / "jarvis.db", base / "data" / "learned.json")
            brain = Brain(cfg, mem, self.rx)
            prompt = brain.build_system_prompt(tone="casual_witty")
            self.assertIn("match depth to the user", prompt)
            self.assertIn("strictly respect negated instructions", prompt)


if __name__ == "__main__":
    unittest.main()
