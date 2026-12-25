from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bootstrap import ensure_default_files
from config import JarvisConfig
from core.agents import AgentStep, VerifierAgent
from core.brain import Brain
from core.hud import FloatingHUD
from core.llm_clients import LLMRouter
from core.memory import MemoryEngine
from core.rag import LocalRAG, _chunk_text
from core.reflex import ReflexEngine
from core.safety import is_immutable_target, validate_generated_code
from core.time_machine import TimeMachine
from main import JarvisApp
from skills import system_skill, timer_skill


class TestV4Regressions(unittest.TestCase):
    def test_safety_alias_and_immutable_checks(self) -> None:
        self.assertFalse(validate_generated_code("import os as o\no.system('ls')\n").allowed)
        self.assertFalse(validate_generated_code("from shutil import rmtree as rm\nrm('x')\n").allowed)
        self.assertFalse(validate_generated_code("import importlib\nimportlib.import_module('os')\n").allowed)
        self.assertTrue(is_immutable_target("./core/safety.py", ROOT))
        self.assertTrue(is_immutable_target(r"core\supervisor.py", ROOT))

    def test_bootstrap_repairs_wrong_json_type(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            ensure_default_files(tmp)
            err_log = tmp / "data" / "error_log.json"
            err_log.write_text('{"wrong": "dict"}', encoding="utf-8")
            repaired = ensure_default_files(tmp)
            self.assertTrue(any("repaired" in r for r in repaired))
            self.assertEqual(json.loads(err_log.read_text(encoding="utf-8")), [])

    def test_rag_no_duplicate_trailing_chunk_and_auto_reindex(self) -> None:
        chunks = _chunk_text("a" * 900, chunk_size=700, overlap=120)
        self.assertEqual(len(chunks), 2)
        with tempfile.TemporaryDirectory() as td:
            kb = Path(td)
            rag = LocalRAG(kb)
            (kb / "one.md").write_text("kubernetes pod deployment notes", encoding="utf-8")
            hits = rag.search("kubernetes")
            self.assertTrue(hits)
            self.assertEqual(hits[0]["source"], "one.md")

    def test_brain_word_boundaries_and_llm_greeting(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = JarvisConfig.from_env(tmp, load_env=False)
            mem = MemoryEngine(tmp / "data" / "mem.db")
            brain = Brain(cfg, mem, ReflexEngine())
            self.assertEqual(brain.select_tone("tell me about breakfast"), "casual_witty")
            self.assertEqual(brain.route("tell me about barcode").tier, "fast")
            self.assertNotIn("Offline Reflex mode", LLMRouter._offline_response("which machine is better"))

    def test_reflex_multi_step_defers_to_swarm(self) -> None:
        rx = ReflexEngine()
        self.assertIsNone(rx.match("open chrome and then search python"))
        self.assertEqual(rx.match("what time is it").action, "get_time")

    def test_verifier_empty_output_fails(self) -> None:
        step = AgentStep(id=1, description="test")
        self.assertFalse(VerifierAgent.verify(step, {"ok": True, "output": ""}))
        self.assertTrue(VerifierAgent.verify(step, {"ok": True, "output": "done"}))

    def test_hud_headless_no_queue_leak(self) -> None:
        hud = FloatingHUD(enabled=False)
        hud.set_state("THINKING")
        self.assertTrue(hud._queue.empty())

    def test_timer_and_volume_invalid_inputs(self) -> None:
        self.assertFalse(timer_skill.set_timer("bad")["ok"])
        self.assertFalse(system_skill.set_volume("bad")["ok"])

    def test_main_remember_empty_and_unique_notes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            app = JarvisApp(base_dir=Path(td), headless=True)
            try:
                self.assertIn("Example", app.handle_command("remember:   "))
                app.handle_command("remember: first note")
                app.handle_command("remember: second note")
                notes = [v for k, v in app.memory.all_preferences().items() if k.startswith("note_")]
                self.assertEqual(len(notes), 2)
            finally:
                app.shutdown()

    def test_time_machine_ignores_nested_snapshots_dir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "a.txt").write_text("hello", encoding="utf-8")
            tm = TimeMachine(root / "snapshots")
            sid = tm.snapshot([root], label="full_root")
            self.assertIsNotNone(sid)
            snap_dir = root / "snapshots" / sid
            self.assertFalse(any(p.name == "snapshots" for p in snap_dir.rglob("*")))


if __name__ == "__main__":
    unittest.main()
