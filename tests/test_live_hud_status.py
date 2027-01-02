"""Tests for dynamic live HUD status labels across first-run setup, voice, and Brain."""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock

import bootstrap_launcher
from core.brain import Brain
from core.hud import FloatingHUD, _render_hud_banner_pil


class TestLiveHudStatus(unittest.TestCase):
    def test_hud_dynamic_status_label_and_render(self) -> None:
        hud = FloatingHUD(enabled=False)
        hud.set_status("Python 42%")
        self.assertEqual(hud.state, "THINKING")
        self.assertEqual(hud.status_label, "Python 42%")

        hud.update_voice_status("initializing")
        self.assertEqual(hud.state, "THINKING")
        self.assertEqual(hud.status_label, "Loading Mic...")

        hud.update_voice_status("transcribing")
        self.assertEqual(hud.status_label, "Understanding...")

        # Verify PIL banner renders both short and longer dynamic labels cleanly
        for lbl in ("Python 42%", "TinyASR Voice...", "Voice AI Models...", "Checking Web...", "Scanning Screen..."):
            img = _render_hud_banner_pil(
                124,
                168,
                1.2,
                0.5,
                "#00e5ff",
                "#083344",
                "#a5f3fc",
                "#010203",
                "THINKING",
                expand_left=True,
                status_label=lbl,
            )
            self.assertEqual(img.size, (124 + 168, 124))

    def test_bootstrap_pip_line_updates_hud_live(self) -> None:
        fake_hud = MagicMock()
        orig = bootstrap_launcher.SETUP_HUD
        bootstrap_launcher.SETUP_HUD = fake_hud
        try:
            bootstrap_launcher._on_pip_line("Downloading pytinyasr-0.1.2-cp311-win_amd64.whl")
            fake_hud.set_state.assert_called_with("THINKING", label="TinyASR Voice...")

            bootstrap_launcher._on_pip_line("Downloading edge_tts-6.1.12-py3-none-any.whl")
            fake_hud.set_state.assert_called_with("THINKING", label="Neural Voice...")

            bootstrap_launcher._on_pip_line("Installing collected packages: Pillow, edge-tts")
            fake_hud.set_state.assert_called_with("THINKING", label="Installing...")
        finally:
            bootstrap_launcher.SETUP_HUD = orig

    def test_brain_skill_hud_labels(self) -> None:
        self.assertEqual(Brain._skill_hud_label("web_skill", "search_web"), "Checking Web...")
        self.assertEqual(Brain._skill_hud_label("web_skill", "get_weather"), "Weather...")
        self.assertEqual(Brain._skill_hud_label("vision_skill", "analyze_screen"), "Scanning Screen...")
        self.assertEqual(Brain._skill_hud_label("files_skill", "find_file"), "Searching Files...")
        self.assertEqual(Brain._skill_hud_label("system_skill", "open_app"), "Opening App...")

    def test_brain_uses_live_llm_for_greeting_and_social_when_online(self) -> None:
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace
        from config import JarvisConfig
        from core.memory import MemoryEngine
        from core.persona import PersonaEngine
        from core.reflex import ReflexEngine

        with tempfile.TemporaryDirectory() as td:
            cfg = JarvisConfig(base_dir=Path(td))
            cfg.groq_api_key = "gsk-test-live-key"
            mem = MemoryEngine(Path(td) / "jarvis.db")
            brain = Brain(cfg, mem, ReflexEngine())

            fake_resp = SimpleNamespace(
                text="Hey Boss, sab naya setup ready hai — batao aaj kis project par kaam karein?",
                provider="groq",
                error="",
            )
            fake_llm = MagicMock()
            fake_llm.generate.return_value = fake_resp
            fake_runtime = SimpleNamespace(llm=fake_llm)

            greeting = brain.build_startup_greeting(
                metrics={"battery_pct": 85},
                runtime=fake_runtime,
                just_provisioned=True,
            )
            self.assertIn("naya setup ready hai", greeting)
            fake_llm.generate.assert_called_once()

            # Online social turn must defer to live AI brain (not return a fixed template)
            self.assertIsNone(brain._try_social_turn("good morning", fake_runtime))

        # Offline fallback varies across repeated calls (anti-repetition)
        persona = PersonaEngine()
        g1 = persona.build_startup_greeting(just_provisioned=True)
        g2 = persona.build_startup_greeting(just_provisioned=True)
        self.assertNotEqual(g1, g2)


if __name__ == "__main__":
    unittest.main()
