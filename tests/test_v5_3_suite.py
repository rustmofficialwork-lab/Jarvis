"""Automated tests for JARVIS v5.5.0 evals, verifier, MCP config, and CI workflow."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from scripts.eval_benchmark import run_benchmark
from scripts.verify_live_setup import run_verification

ROOT = Path(__file__).resolve().parent.parent


class TestV53Suite(unittest.TestCase):
    def test_eval_benchmark_passes_multilingual_cases(self) -> None:
        res = run_benchmark()
        self.assertEqual(res["total_cases"], 30)
        self.assertGreaterEqual(res["intent_accuracy_pct"], 95.0)
        self.assertGreaterEqual(res["task_accuracy_pct"], 95.0)
        self.assertEqual(res["failures"], [])

    def test_verify_live_setup_offline_safe(self) -> None:
        report = run_verification(probe_network=False)
        self.assertEqual(report["version"], "5.5.0")
        self.assertEqual(report["local_model_pinned"], "qwen2.5:1.5b")
        self.assertIn("providers", report)
        self.assertIn("voice", report)
        for prov in ("cerebras", "groq", "gemini", "openrouter", "nvidia", "ollama"):
            self.assertIn(prov, report["providers"])

    def test_mcp_example_config_valid_json(self) -> None:
        mcp_example = ROOT / "data" / "mcp_servers.example.json"
        self.assertTrue(mcp_example.exists())
        data = json.loads(mcp_example.read_text(encoding="utf-8"))
        self.assertIsInstance(data, dict)

    def test_github_actions_ci_present(self) -> None:
        ci = ROOT / ".github" / "workflows" / "ci.yml"
        self.assertTrue(ci.exists())
        content = ci.read_text(encoding="utf-8")
        self.assertIn("unittest discover", content)
        self.assertIn("eval_benchmark.py", content)
        self.assertIn("verify_live_setup.py", content)


if __name__ == "__main__":
    unittest.main()
