"""Tests for selective Leon AI-inspired integrations into JARVIS."""
from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

from config import JarvisConfig
from core.agents import AgentStep, MultiAgentSwarm
from core.experience import ExperienceManager
from core.llm_clients import LLMResponse, LLMRouter
from core.memory import MemoryEngine
from core.skills_loader import SkillsLoader
from main import JarvisApp


class _StubLLM(LLMRouter):
    def __init__(self, config: JarvisConfig):
        super().__init__(config)

    def generate(self, prompt: str, **kwargs) -> LLMResponse:
        return LLMResponse(text="stub-ok", provider="cerebras", model="stub-model")


class TestLeonSelectiveIntegrations(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "skills").mkdir(parents=True, exist_ok=True)
        (self.root / "skills" / "drafts").mkdir(parents=True, exist_ok=True)
        (self.root / "logs").mkdir(parents=True, exist_ok=True)
        (self.root / "data").mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_experience_manager_record_search_counters_and_retention(self) -> None:
        db = self.root / "data" / "jarvis.db"
        exp_dir = self.root / "data" / "experiences"
        mgr = ExperienceManager(db, experiences_dir=exp_dir, max_experiences=10)

        # Single-step or sensitive workflows are rejected.
        self.assertIsNone(mgr.record_experience("single step", [{"description": "only one", "ok": True}]))
        self.assertIsNone(
            mgr.record_experience(
                "store api_key=sk-1234567890abcdef",
                [{"description": "step 1", "ok": True}, {"description": "step 2", "ok": True}],
            )
        )

        exp_id = mgr.record_experience(
            "organize project files and check git status",
            [
                {"description": "list files in workspace", "skill": "files_skill", "action": "list_dir", "ok": True},
                {"description": "run git status", "skill": "developer_skill", "action": "git_status", "ok": True},
            ],
        )
        self.assertIsNotNone(exp_id)
        self.assertTrue((exp_dir / f"{exp_id}.md").exists())

        hits = mgr.find_relevant("check git status in project files", limit=2)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["id"], exp_id)
        self.assertEqual(hits[0]["load_count"], 1)
        self.assertEqual(hits[0]["use_count"], 0)

        self.assertTrue(mgr.mark_used(str(exp_id)))
        listed = mgr.list_experiences(limit=5)
        self.assertEqual(listed[0]["use_count"], 1)

        # Retention cap evicts oldest unused items beyond max_experiences=10.
        for i in range(12):
            mgr.record_experience(
                f"workflow alpha beta number {i}",
                [
                    {"description": f"step a {i}", "ok": True},
                    {"description": f"step b {i}", "ok": True},
                ],
            )
        self.assertLessEqual(mgr.stats()["total_experiences"], 10)

    def test_memory_temporary_context_and_budgeted_recall(self) -> None:
        mem = MemoryEngine(self.root / "data" / "jarvis.db")
        mem.set_preference("Editor", "VSCode")
        self.assertTrue(mem.delete_preference("EDITOR"))
        mem.set_preference("editor", "VSCode")

        with self.assertRaises(ValueError):
            mem.add_temporary_context("my password is supersecret", ttl_seconds=300)

        tid = mem.add_temporary_context("Working on JARVIS release branch today", ttl_seconds=300)
        self.assertGreater(tid, 0)
        temps = mem.get_temporary_context()
        self.assertEqual(len(temps), 1)
        self.assertIn("release branch", temps[0]["content"])

        mem.record_episode("open vscode", "skill", "Opened VSCode", True)
        recall = mem.recall_context("vscode release branch", max_chars=400)
        self.assertLessEqual(int(recall["chars_used"]), 400)
        self.assertIn("release branch", str(recall["prompt_text"]))
        self.assertIn("editor=VSCode", str(recall["prompt_text"]))

        summary = mem.build_owner_profile_summary()
        self.assertIn("editor=VSCode", summary)
        self.assertIn("release branch", summary)

        # Force expiration in DB and verify prune_expired cleans it up.
        with mem._connect() as conn:
            conn.execute("UPDATE temporary_context SET expires_at = ?", (time.time() - 10,))
            conn.commit()
        pruned = mem.prune_expired()
        self.assertEqual(pruned["deleted_temporary"], 1)
        self.assertEqual(mem.get_temporary_context(), [])

    def test_skills_loader_state_schema_search_and_argument_validation(self) -> None:
        skill_file = self.root / "skills" / "math_skill.py"
        skill_file.write_text(
            '"""Math helper skill."""\n'
            'SKILL_DESCRIPTION = "Simple integer math operations"\n'
            'SKILL_ACTIONS = ["add_numbers"]\n\n'
            'def add_numbers(a: int, b: int = 1) -> dict:\n'
            '    """Add two integers."""\n'
            '    return {"ok": True, "output": str(a + b)}\n',
            encoding="utf-8",
        )
        state_path = self.root / "data" / "skills_state.json"
        loader = SkillsLoader(
            base_dir=self.root,
            skills_dir=self.root / "skills",
            drafts_dir=self.root / "skills" / "drafts",
            logs_dir=self.root / "logs",
            state_path=state_path,
        )
        loader.load_all()

        schema = loader.get_action_schema("math_skill", "add_numbers")
        self.assertIsNotNone(schema)
        self.assertEqual(schema["required"], ["a"])

        # Safe scalar coercion ("4" -> 4)
        ok_res = loader.execute("math_skill", "add_numbers", {"a": "4", "b": "6"})
        self.assertTrue(ok_res["ok"])
        self.assertEqual(ok_res["output"], "10")

        # Invalid type rejected cleanly before execution
        bad_type = loader.execute("math_skill", "add_numbers", {"a": "not_a_number"})
        self.assertFalse(bad_type["ok"])
        self.assertTrue(bad_type.get("validation_error"))

        # Missing required argument rejected cleanly
        missing = loader.execute("math_skill", "add_numbers", {})
        self.assertFalse(missing["ok"])
        self.assertTrue(missing.get("validation_error"))

        # Disable persists and blocks execution
        self.assertTrue(loader.disable_skill("math_skill")["ok"])
        disabled_res = loader.execute("math_skill", "add_numbers", {"a": 1})
        self.assertFalse(disabled_res["ok"])
        self.assertTrue(disabled_res.get("disabled"))
        self.assertEqual(loader.search_skills("math"), [])
        self.assertEqual(len(loader.search_skills("math", include_disabled=True)), 1)

        # Reloading loader honors persisted disabled state
        loader2 = SkillsLoader(
            base_dir=self.root,
            skills_dir=self.root / "skills",
            drafts_dir=self.root / "skills" / "drafts",
            logs_dir=self.root / "logs",
            state_path=state_path,
        )
        loader2.load_all()
        self.assertFalse(loader2.is_skill_enabled("math_skill"))
        self.assertTrue(loader2.enable_skill("math_skill")["ok"])
        self.assertTrue(loader2.execute("math_skill", "add_numbers", {"a": 2})["ok"])

    def test_swarm_duplicate_guard_deadline_experience_and_turn_trace(self) -> None:
        skill_file = self.root / "skills" / "demo_skill.py"
        skill_file.write_text(
            'SKILL_DESCRIPTION = "Demo skill"\n'
            'SKILL_ACTIONS = ["ping", "slow"]\n'
            'import time\n'
            'def ping(tag: str = "a") -> dict:\n'
            '    return {"ok": True, "output": f"pong:{tag}"}\n'
            'def slow() -> dict:\n'
            '    time.sleep(0.25)\n'
            '    return {"ok": True, "output": "done"}\n',
            encoding="utf-8",
        )
        cfg = JarvisConfig.from_env(self.root)
        llm = _StubLLM(cfg)
        loader = SkillsLoader(self.root, self.root / "skills", self.root / "skills" / "drafts", self.root / "logs")
        loader.load_all()
        exp_mgr = ExperienceManager(self.root / "data" / "jarvis.db", experiences_dir=self.root / "data" / "experiences")
        swarm = MultiAgentSwarm(llm, loader, experience_manager=exp_mgr, logs_dir=self.root / "logs")

        # 1. Duplicate call guard blocks identical second call
        swarm.planner.plan = lambda goal, avail, experience_hints=None: [
            AgentStep(id=1, description="first ping", skill="demo_skill", action="ping", params={"tag": "x"}),
            AgentStep(id=2, description="duplicate ping", skill="demo_skill", action="ping", params={"tag": "x"}),
        ]
        dup_res = swarm.run("duplicate ping test")
        self.assertFalse(dup_res["ok"])
        self.assertTrue(dup_res["steps"][1].get("duplicate_blocked"))

        # 2. Verified multi-step run records procedural experience + JSONL turn trace
        swarm.planner.plan = lambda goal, avail, experience_hints=None: [
            AgentStep(id=1, description="ping alpha", skill="demo_skill", action="ping", params={"tag": "a"}),
            AgentStep(id=2, description="ping beta", skill="demo_skill", action="ping", params={"tag": "b"}),
        ]
        ok_res = swarm.run("run alpha and beta pings")
        self.assertTrue(ok_res["ok"])
        self.assertEqual(exp_mgr.stats()["total_experiences"], 1)
        turn_logs = list((self.root / "logs" / "turns").glob("*.jsonl"))
        self.assertEqual(len(turn_logs), 1)

        # 3. Shared deadline budget stops runaway run
        swarm.planner.plan = lambda goal, avail, experience_hints=None: [
            AgentStep(id=1, description="slow 1", skill="demo_skill", action="slow"),
            AgentStep(id=2, description="slow 2", skill="demo_skill", action="slow"),
        ]
        dl_res = swarm.run("slow deadline test", max_retries=0, step_timeout_sec=5.0, run_deadline_sec=0.1)
        self.assertFalse(dl_res["ok"])

    def test_brain_slash_commands_end_to_end(self) -> None:
        app = JarvisApp(base_dir=self.root, headless=True)
        try:
            skills_json = json.loads(app.handle_command("/skills"))
            self.assertIsInstance(skills_json, list)

            temp_reply = app.handle_command("/remember-temp 30 Preparing sprint demo")
            self.assertIn("Temporary context saved", temp_reply)

            mem_json = json.loads(app.handle_command("/memory"))
            self.assertEqual(mem_json["stats"]["temporary_items"], 1)
            self.assertIn("Preparing sprint demo", mem_json["profile_summary"])

            exp_json = json.loads(app.handle_command("/experiences"))
            self.assertIn("stats", exp_json)

            usage_json = json.loads(app.handle_command("/usage"))
            self.assertIn("providers", usage_json)
        finally:
            app.shutdown()


if __name__ == "__main__":
    unittest.main()
