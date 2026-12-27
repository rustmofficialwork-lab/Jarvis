"""Automated tests for JARVIS v5.2.0 SelfEvolutionEngine."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from config import JarvisConfig
from core.evolution import SelfEvolutionEngine
from core.llm_clients import LLMRouter
from core.self_healing import SelfHealingEngine
from core.time_machine import TimeMachine


class TestSelfEvolutionEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.cfg = JarvisConfig.from_env(base_dir=self.base, load_env=False)
        (self.base / "core").mkdir(parents=True, exist_ok=True)
        (self.base / "skills" / "drafts").mkdir(parents=True, exist_ok=True)
        self.tm = TimeMachine(self.cfg.snapshots_dir)
        self.llm = LLMRouter(self.cfg)
        self.healer = SelfHealingEngine(
            base_dir=self.base,
            data_dir=self.cfg.data_dir,
            sandbox_dir=self.cfg.sandbox_dir,
            logs_dir=self.cfg.logs_dir,
            time_machine=self.tm,
            llm=self.llm,
        )
        self.evo = SelfEvolutionEngine(
            base_dir=self.base,
            data_dir=self.cfg.data_dir,
            drafts_dir=self.cfg.drafts_dir,
            sandbox_dir=self.cfg.sandbox_dir,
            logs_dir=self.cfg.logs_dir,
            time_machine=self.tm,
            self_healer=self.healer,
            llm=self.llm,
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_audit_health_detects_recurring_errors_and_syntax_issue(self) -> None:
        bad = self.base / "skills" / "broken.py"
        bad.write_text("def oops(:\n    pass\n", encoding="utf-8")
        self.healer.capture_error(bad, "run broken", "SyntaxError: invalid syntax")
        self.healer.capture_error(bad, "run broken", "SyntaxError: invalid syntax")
        report = self.evo.audit_health()
        self.assertFalse(report["ok"])
        self.assertEqual(len(report["syntax_issues"]), 1)
        self.assertTrue(any("recurring errors" in r for r in report["recommendations"]))

    def test_blocks_immutable_and_outside_paths(self) -> None:
        safety_file = self.base / "core" / "safety.py"
        safety_file.write_text("# immutable\n", encoding="utf-8")
        res = self.evo.propose_upgrade("Edit safety", kind="patch", target_file=safety_file)
        self.assertFalse(res["ok"])
        self.assertTrue(res.get("blocked"))

        outside = self.base.parent / "outside.py"
        res_out = self.evo.propose_upgrade("Escape", kind="patch", target_file=outside)
        self.assertFalse(res_out["ok"])

    def test_requires_confirmation_before_applying(self) -> None:
        prop_res = self.evo.propose_upgrade("Add helper skill", title="Helper", kind="skill")
        self.assertTrue(prop_res["ok"])
        pid = prop_res["proposal"]["id"]
        apply_res = self.evo.approve_and_apply(pid, confirmed=False)
        self.assertFalse(apply_res["ok"])
        self.assertTrue(apply_res.get("confirmation_required"))

    def test_skill_evolution_ast_blocks_unsafe_and_accepts_safe(self) -> None:
        p1 = self.evo.propose_upgrade("Bad skill", title="bad_skill", kind="skill")["proposal"]["id"]
        bad_res = self.evo.approve_and_apply(
            p1,
            confirmed=True,
            skill_code_generator=lambda _g: "import os\nos.system('rm -rf /')\n",
        )
        self.assertFalse(bad_res["ok"])
        self.assertIn("AST safety", bad_res["note"])

        p2 = self.evo.propose_upgrade("Unit converter", title="unit_conv", kind="skill")["proposal"]["id"]
        safe_code = (
            'SKILL_META = {"name": "unit_conv", "actions": ["c_to_f"]}\n'
            "def run(action, params):\n"
            '    return {"ok": True, "output": str(float(params.get("c", 0)) * 9 / 5 + 32)}\n'
        )
        ok_res = self.evo.approve_and_apply(
            p2,
            confirmed=True,
            skill_code_generator=lambda _g: safe_code,
        )
        self.assertTrue(ok_res["ok"])
        self.assertTrue((self.cfg.drafts_dir / "evo_unit_conv.py").exists())

    def test_patch_apply_and_rollback(self) -> None:
        target = self.base / "skills" / "demo_skill.py"
        original = "def add(a, b):\n    return a - b\n"
        fixed = "def add(a, b):\n    return a + b\n"
        target.write_text(original, encoding="utf-8")

        pid = self.evo.propose_upgrade(
            "Fix add bug",
            title="fix_add",
            kind="patch",
            target_file=target,
            error_context="add(2, 3) returned -1 instead of 5",
        )["proposal"]["id"]
        res = self.evo.approve_and_apply(
            pid,
            confirmed=True,
            patch_generator=lambda _src, _err: fixed,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(target.read_text(encoding="utf-8"), fixed)
        self.assertTrue(bool(res["snapshot_id"]))

        rb = self.evo.rollback_last()
        self.assertTrue(rb["ok"])
        self.assertEqual(target.read_text(encoding="utf-8"), original)

    def test_reject_proposal(self) -> None:
        pid = self.evo.propose_upgrade("Unwanted tweak", kind="skill")["proposal"]["id"]
        rej = self.evo.reject_proposal(pid, reason="Not needed")
        self.assertTrue(rej["ok"])
        self.assertEqual(rej["proposal"]["status"], "rejected")


if __name__ == "__main__":
    unittest.main()
