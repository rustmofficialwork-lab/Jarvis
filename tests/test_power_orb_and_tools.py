"""Tests for Floating Orb upgrades, Smart Tool-Calling ReAct loop, web search, and productivity skill."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from core.hud import FloatingHUD
from core.llm_clients import LLMResponse
from main import JarvisApp
from skills.productivity_skill import add_todo, calculate, complete_todo, list_todos
from skills.web_skill import _parse_ddg_html, search_web


class TestPowerOrbAndTools(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_hud_position_persistence_clamp_snap_and_headless_toast(self) -> None:
        state_file = self.root / "data" / "hud_state.json"
        hud = FloatingHUD(enabled=False, state_path=state_file)
        hud._save_position(140, 220)
        self.assertTrue(state_file.exists())

        hud2 = FloatingHUD(enabled=False, state_path=state_file)
        self.assertEqual(hud2._saved_pos, (140, 220))

        # Magnetic edge snap and out-of-bounds clamping
        self.assertEqual(FloatingHUD.clamp_and_snap_position(-50, 5, 124, 1920, 1080), (12, 12))
        self.assertEqual(FloatingHUD.clamp_and_snap_position(1900, 1050, 124, 1920, 1080), (1920 - 124 - 12, 1080 - 124 - 12))
        self.assertEqual(FloatingHUD.clamp_and_snap_position(500, 400, 124, 1920, 1080), (500, 400))

        # Headless toast must not leak into queue
        hud2.show_toast("Hello sir")
        self.assertTrue(hud2._toast_queue.empty())

    def test_productivity_calculator_and_todos(self) -> None:
        self.assertEqual(calculate("2 + 3 * 4")["output"], "2 + 3 * 4 = 14")
        self.assertEqual(calculate("sqrt(144)")["output"], "sqrt(144) = 12")
        self.assertFalse(calculate("__import__('os').system('echo hi')")["ok"])
        self.assertFalse(calculate("2 ** 5000")["ok"])

        class _Cfg:
            data_dir = self.root / "data"

        ctx = {"config": _Cfg()}
        added = add_todo("Ship JARVIS floating orb", priority="high", context=ctx)
        self.assertTrue(added["ok"])
        tid = int(added["id"])

        # Sensitive data blocked in todos
        self.assertFalse(add_todo("save api_key=sk-1234567890abcdef", context=ctx)["ok"])

        listed = list_todos(context=ctx)
        self.assertTrue(listed["ok"])
        self.assertEqual(len(listed["todos"]), 1)

        done = complete_todo(tid, context=ctx)
        self.assertTrue(done["ok"])
        self.assertEqual(list_todos(context=ctx)["todos"], [])

    def test_web_skill_ddg_parser_and_empty_query(self) -> None:
        self.assertFalse(search_web("")["ok"])
        sample_html = (
            '<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fai">AI News</a>'
            '<a class="result__snippet">Latest breakthroughs in AI assistants.</a>'
        )
        items = _parse_ddg_html(sample_html, max_results=3)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["url"], "https://example.com/ai")
        self.assertIn("AI News", items[0]["title"])
        self.assertIn("breakthroughs", items[0]["snippet"])

    def test_brain_autonomous_tool_calling_loop_and_slash_commands(self) -> None:
        import shutil
        src_skill = Path(__file__).resolve().parent.parent / "skills" / "productivity_skill.py"
        (self.root / "skills").mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_skill, self.root / "skills" / "productivity_skill.py")
        app = JarvisApp(base_dir=self.root, headless=True)
        try:
            # Verify slash commands work offline right away
            self.assertIn("= 42", app.handle_command("/calc 6 * 7"))
            add_out = app.handle_command("/todo add Test JARVIS orb")
            self.assertIn("Added to-do #1", add_out)
            self.assertIn("Test JARVIS orb", app.handle_command("/todos"))
            self.assertIn("completed", app.handle_command("/todo done 1"))

            # Verify HUD Quick Command Bar callback is wired
            self.assertIsNotNone(app.hud.on_submit_command)
            self.assertIn("= 25", app.hud.on_submit_command("/calc 5 * 5"))

            # Verify bounded autonomous tool-calling ReAct loop with a fake multi-turn LLM
            calls = {"n": 0}
            def _fake_generate(prompt: str, **kwargs) -> LLMResponse:
                calls["n"] += 1
                if calls["n"] == 1:
                    return LLMResponse(
                        text=json.dumps({"tool_call": {"skill": "productivity_skill", "action": "calculate", "params": {"expression": "15 * 12"}}}),
                        provider="cerebras",
                        model="stub",
                    )
                self.assertIn("15 * 12 = 180", prompt)
                return LLMResponse(text="15 times 12 is 180.", provider="cerebras", model="stub")

            app.llm.generate = _fake_generate  # type: ignore[method-assign]
            reply = app.handle_command("What is fifteen multiplied by twelve?")
            self.assertEqual(reply, "15 times 12 is 180.")
            self.assertEqual(calls["n"], 2)
        finally:
            app.shutdown()


if __name__ == "__main__":
    unittest.main()
