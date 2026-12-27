"""Automated tests for JARVIS v5.5.0 PersonaEngine."""
from __future__ import annotations

import random
import tempfile
import unittest
from pathlib import Path

from config import JarvisConfig
from core.brain import Brain
from core.memory import MemoryEngine
from core.persona import PersonaEngine
from core.reflex import ReflexEngine


class TestPersonaEngine(unittest.TestCase):
    def test_detect_language_english_hinglish_hindi(self) -> None:
        self.assertEqual(PersonaEngine.detect_language("मुझे एक गाना सुनाओ"), "hindi")
        self.assertEqual(PersonaEngine.detect_language("bro chrome kholo yaar"), "hinglish")
        self.assertEqual(PersonaEngine.detect_language("What is the weather today?"), "english")

    def test_anti_repetition_rotation(self) -> None:
        persona = PersonaEngine(user_title="Boss", default_language="hinglish", history_size=2)
        rng = random.Random(42)
        picks = [persona.pick_cue("listening", language="hinglish", rng=rng) for _ in range(10)]
        # No two consecutive identical phrases
        for prev, curr in zip(picks, picks[1:]):
            self.assertNotEqual(prev, curr)
        self.assertTrue(all(isinstance(p, str) and p.strip() for p in picks))

    def test_all_languages_and_kinds(self) -> None:
        persona = PersonaEngine(user_title="Sir")
        for kind in ("listening", "thinking", "ack", "error"):
            for lang in ("hinglish", "english", "hindi"):
                cue = persona.pick_cue(kind, language=lang)
                self.assertTrue(bool(cue.strip()))

    def test_tip_restraint_and_mood_rules(self) -> None:
        self.assertFalse(PersonaEngine.should_add_tip("execute", "casual_witty"))
        self.assertFalse(PersonaEngine.should_add_tip("permission", "casual_witty"))
        self.assertFalse(PersonaEngine.should_add_tip("answer", "crisp"))
        self.assertTrue(PersonaEngine.should_add_tip("answer", "casual_witty"))

        persona = PersonaEngine()
        crisp_rules = persona.style_prompt_rules("crisp", intent_type="execute")
        self.assertIn("zero-joke", crisp_rules)
        casual_rules = persona.style_prompt_rules("casual_witty", intent_type="answer")
        self.assertIn("light wit", casual_rules)

    def test_brain_system_prompt_includes_persona_rules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cfg = JarvisConfig.from_env(base_dir=base, load_env=False)
            mem = MemoryEngine(base / "data" / "jarvis.db", base / "data" / "learned.json")
            rx = ReflexEngine(base / "data" / "learned.json")
            brain = Brain(cfg, mem, rx)
            prompt = brain.build_system_prompt(tone="casual_witty")
            self.assertIn("Conversational style:", prompt)
            self.assertIn("never repeating the exact same phrase", prompt)
            self.assertIn("Answer clarity rule:", prompt)


    def test_smart_filler_skip_and_dynamic_variety(self) -> None:
        self.assertFalse(PersonaEngine.should_speak_filler(120.0))
        self.assertTrue(PersonaEngine.should_speak_filler(850.0))
        opener = PersonaEngine.extract_opener("Got it, checking your files now.")
        self.assertEqual(opener, "Got it, checking")
        rule = PersonaEngine.build_variety_rule([opener, "Sure thing"])
        self.assertIn("Got it, checking", rule)
        self.assertIn("Sure thing", rule)
        self.assertIn("Bilkul", rule)


    def test_generate_dynamic_cue_brain_and_fallback(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        persona = PersonaEngine(user_title="Boss", default_language="hinglish")
        # 1. Online Brain generates a fresh line for any unseen situation
        fake_llm = MagicMock()
        fake_llm.generate.return_value = SimpleNamespace(provider="groq", text="File ready hai, check kar lo.")
        out = persona.generate_dynamic_cue("custom_unseen_event", context="export finished", llm=fake_llm)
        self.assertEqual(out, "File ready hai, check kar lo.")

        # 2. Offline Brain falls back safely so JARVIS is never silent
        offline_llm = MagicMock()
        offline_llm.generate.return_value = SimpleNamespace(provider="offline", text="")
        fb = persona.generate_dynamic_cue("ack", context="done", llm=offline_llm)
        self.assertTrue(bool(fb.strip()))


if __name__ == "__main__":
    unittest.main()
