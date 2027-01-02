"""Tests for Smart JARVIS conversational intelligence upgrades."""
from __future__ import annotations

import datetime as dt
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.llm_clients import LLMResponse
from core.persona import PersonaEngine
from core.voice import clean_for_speech
from main import JarvisApp

ROOT = Path(__file__).resolve().parent.parent


class TestSmartJarvis(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        shutil.copytree(ROOT / "skills", self.root / "skills")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_context_aware_cues_and_startup_greetings(self) -> None:
        p = PersonaEngine(user_title="Boss", default_language="hinglish")
        self.assertEqual(p.classify_cue_kind("aaj ka mausam kaisa hai"), "searching")
        self.assertEqual(p.classify_cue_kind("python bug debug karo"), "coding")
        self.assertEqual(p.classify_cue_kind("screen dekho error aa raha hai"), "vision")
        self.assertEqual(p.classify_cue_kind("chrome kholo"), "action")

        search_cue = p.pick_cue("thinking", command="aaj ki latest news kya hai")
        self.assertTrue(any(w in search_cue.lower() for w in ("live", "online", "fresh", "check")))

        morning = p.build_startup_greeting(
            now=dt.datetime(2027, 1, 2, 9, 30),
            metrics={"battery_pct": 85, "battery_plugged": False},
            pending_todos=2,
            user_name="Rustom",
        )
        self.assertIn("Good morning Rustom", morning)
        self.assertIn("85%", morning)
        self.assertIn("2 tasks", morning)

        night = p.build_startup_greeting(now=dt.datetime(2027, 1, 2, 23, 45), user_name="Boss")
        self.assertIn("Late night", night)

    def test_social_turns_and_empathy_responses(self) -> None:
        app = JarvisApp(base_dir=self.root, headless=True)
        try:
            gm = app.handle_command("good morning")
            self.assertTrue("morning" in gm.lower() or "suprabhat" in gm.lower())

            gn = app.handle_command("good night")
            self.assertTrue("good night" in gn.lower() or "shubh ratri" in gn.lower())

            how = app.handle_command("kaise ho jarvis")
            self.assertTrue(len(how) > 10)

            thanks = app.handle_command("thank you")
            self.assertTrue(len(thanks) > 5)

            tired = app.handle_command("bahut thak gaya hoon")
            self.assertIn("break", tired.lower())
        finally:
            app.shutdown()

    def test_auto_learning_personal_memory_and_weather_city(self) -> None:
        app = JarvisApp(base_dir=self.root, headless=True)
        try:
            r1 = app.handle_command("Mera naam Rustom hai")
            self.assertIn("Rustom", r1)
            self.assertEqual(app.memory.get_preference("user_name"), "Rustom")

            r2 = app.handle_command("Main Delhi me rehta hoon")
            self.assertIn("Delhi", r2)
            self.assertEqual(app.memory.get_preference("city"), "Delhi")

            # Must still NEVER auto-learn sensitive credentials
            app.handle_command("my password is super_secret_password_123")
            self.assertNotIn("super_secret_password_123", str(app.memory.all_preferences()))

            # Weather reflex automatically uses saved city ("Delhi")
            fake_wttr = {
                "current_condition": [{
                    "temp_C": "22",
                    "FeelsLikeC": "21",
                    "humidity": "45",
                    "windspeedKmph": "9",
                    "weatherDesc": [{"value": "Sunny"}],
                }],
                "nearest_area": [{"areaName": [{"value": "Delhi"}]}],
            }
            with mock.patch("core.http_client.request_json", return_value=fake_wttr):
                w = app.handle_command("aaj ka mausam kaisa hai")
            self.assertIn("Delhi", w)
            self.assertIn("22", w)
            self.assertIn("Sunny", w)
        finally:
            app.shutdown()

    def test_natural_spoken_reminders_and_multi_intent_chaining(self) -> None:
        app = JarvisApp(base_dir=self.root, headless=True)
        try:
            with mock.patch("skills.timer_skill.threading.Timer") as mock_timer:
                mock_timer.return_value = mock.MagicMock()
                rem1 = app.handle_command("10 minute baad yaad dilana paani peena hai")
                self.assertIn("10 minute", rem1)
                self.assertIn("paani peena hai", rem1)
                self.assertEqual(mock_timer.call_args.args[0], 600)

                rem2 = app.handle_command("remind me to call mom in 5 minutes")
                self.assertIn("5 minute", rem2)
                self.assertIn("call mom", rem2)
                self.assertEqual(mock_timer.call_args.args[0], 300)

            # Multi-intent chaining: social greeting + instant reflex in a single sentence
            chained = app.handle_command("Good morning, time batao")
            self.assertTrue("morning" in chained.lower() or "suprabhat" in chained.lower())
            self.assertIn("Abhi time hai", chained)
        finally:
            app.shutdown()

    def test_live_web_auto_check_and_speech_cleaner(self) -> None:
        app = JarvisApp(base_dir=self.root, headless=True)
        try:
            self.assertTrue(app.brain._needs_live_web_check("aaj ki latest news batao"))
            self.assertTrue(app.brain._needs_live_web_check("bitcoin price kya hai"))
            self.assertFalse(app.brain._needs_live_web_check("explain python decorators"))

            fake_ddg_html = (
                '<a class="result__a" href="https://example.com/news">Tech Update</a>'
                '<a class="result__snippet">AI models got 2x faster today</a>'
            )
            captured_prompts: list[str] = []

            def _fake_llm(prompt: str, **_kwargs) -> LLMResponse:
                captured_prompts.append(prompt)
                return LLMResponse(text="Aaj ki top news: AI models 2x faster ho gaye hain.", provider="cerebras", model="stub")

            app.llm.generate = _fake_llm  # type: ignore[method-assign]
            with mock.patch("core.http_client.request_text", return_value=fake_ddg_html):
                ans = app.handle_command("aaj ki latest news batao")
            self.assertIn("AI models", ans)
            self.assertTrue(any("Verified live web search results" in p for p in captured_prompts))
        finally:
            app.shutdown()

        # Anti-robot speech cleaner strips markdown, links, URLs, and code blocks
        cleaned = clean_for_speech(
            "### **Update**\n- Visit [Docs](https://example.com/a) or https://foo.bar/baz\n```python\nprint(1)\n```"
        )
        self.assertNotIn("**", cleaned)
        self.assertNotIn("###", cleaned)
        self.assertNotIn("https://", cleaned)
        self.assertIn("Docs", cleaned)
        self.assertIn("code screen par ready hai", cleaned)


if __name__ == "__main__":
    unittest.main()
