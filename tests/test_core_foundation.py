from __future__ import annotations

import json
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bootstrap import ensure_default_files
from config import JarvisConfig, load_dotenv_file, save_env_key
from core.benchmark import SelfBenchmark
from core.cache import PromptCache
from core.memory import MemoryEngine
from core.rag import LocalRAG
from core.safety import (
    check_self_edit_allowed,
    classify_command,
    is_immutable_target,
    is_path_within,
    validate_generated_code,
)
from core.time_machine import TimeMachine
from updater import parse_semver


class TestConfigAndBootstrap(unittest.TestCase):
    def test_bootstrap_creates_and_repairs_corrupt_json(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            created = ensure_default_files(tmp)
            self.assertIn(".env", created)
            self.assertIn("data/mcp_servers.json", created)
            err_log = tmp / "data" / "error_log.json"
            err_log.write_text("{broken json", encoding="utf-8")
            repaired = ensure_default_files(tmp)
            self.assertTrue(any("repaired" in r for r in repaired))
            self.assertEqual(json.loads(err_log.read_text(encoding="utf-8")), [])

    def test_env_save_and_load(self):
        with tempfile.TemporaryDirectory() as td:
            env = Path(td) / ".env"
            save_env_key("GEMINI_FAST_MODEL", "gemini-4-hydrogen", env)
            save_env_key("JARVIS_USER_TITLE", "Captain", env)
            loaded = load_dotenv_file(env, override=True)
            self.assertEqual(loaded["GEMINI_FAST_MODEL"], "gemini-4-hydrogen")
            self.assertEqual(loaded["JARVIS_USER_TITLE"], "Captain")

    def test_semver_parse(self):
        self.assertGreater(parse_semver("v4.1.0"), parse_semver("4.0.9"))
        self.assertEqual(parse_semver("v4.0.0"), (4, 0, 0))


class TestSafetyAndTimeMachine(unittest.TestCase):
    def test_command_classification(self):
        self.assertFalse(classify_command("rm -rf /").allowed)
        self.assertFalse(classify_command("format C:").allowed)
        self.assertEqual(classify_command("shutdown /s /t 0").risk, "confirm")
        self.assertEqual(classify_command("time kya hua").risk, "safe")

    def test_immutable_core_protection(self):
        self.assertTrue(is_immutable_target(ROOT / "core" / "safety.py", ROOT))
        self.assertTrue(is_immutable_target(ROOT / "core" / "supervisor.py", ROOT))
        self.assertFalse(is_immutable_target(ROOT / "skills" / "system_skill.py", ROOT))
        allowed, reasons = check_self_edit_allowed(ROOT / "core" / "safety.py", "x = 1\n", ROOT)
        self.assertFalse(allowed)
        self.assertTrue(reasons)

    def test_ast_code_validation(self):
        self.assertTrue(validate_generated_code("def add(a, b):\n    return a + b\n").allowed)
        self.assertFalse(validate_generated_code("import os\nos.system('dir')\n").allowed)
        self.assertFalse(validate_generated_code("eval('1+1')\n").allowed)
        self.assertFalse(validate_generated_code("def broken(:\n").allowed)
        self.assertFalse(is_path_within(ROOT.parent / "outside.py", ROOT))

    def test_time_machine_snapshot_and_undo(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            f = tmp / "notes.txt"
            f.write_text("original", encoding="utf-8")
            tm = TimeMachine(tmp / "snaps")
            snap_id = tm.snapshot([f], label="edit_notes")
            self.assertIsNotNone(snap_id)
            f.write_text("modified", encoding="utf-8")
            res = tm.undo_last_action()
            self.assertTrue(res["ok"])
            self.assertEqual(f.read_text(encoding="utf-8"), "original")


class TestMemoryCacheRAGBenchmark(unittest.TestCase):
    def test_memory_layers_and_reflex_promotion(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            rx_path = tmp / "learned_reflexes.json"
            mem = MemoryEngine(tmp / "mem.db", learned_reflexes_path=rx_path, promotion_threshold=3)
            mem.set_preference("lang", "Hinglish")
            self.assertEqual(mem.get_preference("lang"), "Hinglish")
            for _ in range(3):
                mem.record_episode("mera status check", "reflex", "All good", True)
            items = json.loads(rx_path.read_text(encoding="utf-8"))
            self.assertTrue(any("mera status check" in r["trigger"] for r in items))
            eps = mem.find_relevant_episodes("status check")
            self.assertTrue(eps)

    def test_conversation_history_persists_and_filters_sensitive_turns(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "memory.db"
            memory = MemoryEngine(db_path, short_term_limit=2)
            memory.add_turn("user", "first safe turn")
            memory.add_turn("assistant", "safe reply")
            memory.add_turn("user", "my password is example-secret")
            memory.add_turn("assistant", "last safe reply")

            restored = MemoryEngine(db_path, short_term_limit=2)
            turns = restored.recent_turns()
            self.assertEqual([turn["content"] for turn in turns], ["safe reply", "last safe reply"])
            with closing(restored._connect()) as conn, conn:
                persisted = [row[0] for row in conn.execute(
                    "SELECT content FROM conversation_history ORDER BY id"
                )]
            self.assertEqual(persisted, ["safe reply", "last safe reply"])
            with closing(restored._connect()) as conn, conn:
                conn.execute(
                    """
                    INSERT INTO episodic (command, route, outcome, success, error_text, fix_note, correction, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    ("my password is old-secret", "llm", "response", 0, "", "", "", 1.0),
                )
                conn.commit()
            self.assertEqual(restored.find_relevant_episodes("password"), [])

    def test_prompt_cache_hit_and_expiry(self):
        with tempfile.TemporaryDirectory() as td:
            cache = PromptCache(Path(td) / "cache.db")
            key = cache.make_key("Hello World", "sys", "fast")
            self.assertIsNone(cache.get(key))
            cache.set(key, "cached reply", provider="gemini", ttl_sec=60)
            self.assertEqual(cache.get(key), "cached reply")
            self.assertEqual(cache.stats()["session_hits"], 1)

    def test_local_rag_bm25_search(self):
        with tempfile.TemporaryDirectory() as td:
            kb = Path(td)
            (kb / "docker_notes.md").write_text("Docker compose up builds containers fast.\n", encoding="utf-8")
            (kb / "cooking.txt").write_text("Pasta boils in salted water for ten minutes.\n", encoding="utf-8")
            rag = LocalRAG(kb)
            stats = rag.index()
            self.assertEqual(stats["files"], 2)
            hits = rag.search("docker containers")
            self.assertTrue(hits)
            self.assertEqual(hits[0]["source"], "docker_notes.md")

    def test_benchmark_detects_weak_spot(self):
        with tempfile.TemporaryDirectory() as td:
            b = SelfBenchmark(Path(td) / "bench.json")
            for _ in range(4):
                b.record("flaky_skill", 200.0, False)
            rep = b.report()
            self.assertTrue(rep["weak_spots"])


if __name__ == "__main__":
    unittest.main()
