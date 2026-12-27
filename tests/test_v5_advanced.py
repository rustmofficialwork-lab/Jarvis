"""Unit and integration tests for JARVIS v5.0.0 advanced upgrades."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from config import JarvisConfig
from core.agents import AgentStep, MultiAgentSwarm
from core.backup import BackupManager
from core.llm_clients import LLMRouter, PRIMARY_CLOUD_PROVIDERS, _format_http_error
from core.logging_system import configure_structured_logging, redact_secrets, write_crash_report
from core.platform_info import collect_platform_report, detect_os, detect_resources, recommend_profile
from core.secure_store import SecureCredentialStore, mask_secret
from core.settings_ui import PROVIDERS, check_provider_connection
from core.voice import VoiceEngine


class TestV5PlatformAndSecurity(unittest.TestCase):
    def test_platform_detection_report(self) -> None:
        os_info = detect_os()
        self.assertIn(os_info["os"], {"windows", "macos", "linux"})
        res = detect_resources()
        self.assertGreaterEqual(res["cpu_count"], 1)
        self.assertEqual(recommend_profile({"ram_total_gb": 4, "cpu_count": 2}), "lite")
        self.assertEqual(recommend_profile({"ram_total_gb": 16, "cpu_count": 8}), "performance")
        report = collect_platform_report()
        self.assertIn("audio", report)
        self.assertIn("gui", report)
        self.assertIn("ollama", report)
        self.assertEqual(report["ollama"]["pinned_model"], "qwen2.5:1.5b")

    def test_secret_masking_and_redaction(self) -> None:
        self.assertEqual(mask_secret(""), "")
        self.assertTrue(mask_secret("sk-1234567890abcdef").endswith("cdef"))
        self.assertNotIn("123456", mask_secret("sk-1234567890abcdef"))
        scrubbed = redact_secrets("Authorization: Bearer supersecretvalue123456 and gsk_abcdefghijklmnop1234")
        self.assertNotIn("supersecretvalue123456", scrubbed)
        self.assertNotIn("gsk_abcdefghijklmnop1234", scrubbed)
        self.assertIn("[REDACTED]", scrubbed)

    def test_secure_credential_store_and_backup(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "data").mkdir()
            (root / "knowledge").mkdir()
            (root / "data" / "notes.txt").write_text("hello jarvis", encoding="utf-8")
            (root / "knowledge" / "doc.md").write_text("local rag doc", encoding="utf-8")

            store = SecureCredentialStore(root, prefer_keyring=False)
            backend = store.set_secret("GROQ_API_KEY", "gsk_test_value_1234567890")
            self.assertIn(backend, {"encrypted-vault", "dotenv-file"})
            self.assertEqual(store.get_secret("GROQ_API_KEY"), "gsk_test_value_1234567890")

            mgr = BackupManager(root)
            res = mgr.create_backup(include_env=False, keep_last=2)
            self.assertTrue(res["ok"])
            self.assertEqual(res["files"], 2)
            ver = mgr.verify_backup(Path(res["path"]))
            self.assertTrue(ver["ok"])
            self.assertEqual(ver["files_verified"], 2)

    def test_structured_logging_and_crash_report(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            logs_dir = Path(td) / "logs"
            log_file = configure_structured_logging(logs_dir)
            self.assertTrue(log_file.name.endswith(".jsonl"))
            report = write_crash_report(logs_dir, "test_ctx api_key=MYSECRETKEY12345", RuntimeError("boom sk-1234567890abcdef"))
            self.assertTrue(report.exists())
            content = report.read_text(encoding="utf-8")
            self.assertNotIn("MYSECRETKEY12345", content)
            self.assertNotIn("sk-1234567890abcdef", content)
            parsed = json.loads(content)
            self.assertEqual(parsed["error_type"], "RuntimeError")


class TestV5ProvidersSettingsAndVoice(unittest.TestCase):
    def test_five_cloud_providers_and_pinned_local_model(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = JarvisConfig.from_env(Path(td), load_env=False)
            self.assertEqual(PRIMARY_CLOUD_PROVIDERS, ("cerebras", "groq", "gemini", "openrouter", "nvidia"))
            self.assertEqual(cfg.ollama_model, "qwen2.5:1.5b")
            summary = cfg.safe_summary()
            self.assertIn("cerebras", summary["models"])
            self.assertEqual(summary["local_model_pinned"], "qwen2.5:1.5b")
            self.assertEqual(set(PROVIDERS.keys()), {"Cerebras", "Groq", "Gemini", "OpenRouter", "NVIDIA"})

    def test_provider_status_and_health_check_empty_key(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = JarvisConfig.from_env(Path(td), load_env=False)
            cfg.cerebras_api_key = ""
            cfg.groq_api_key = "gsk_dummy"
            router = LLMRouter(cfg)
            st = router.get_provider_status()
            self.assertEqual(st["cerebras"]["status"], "not_configured")
            self.assertEqual(st["groq"]["status"], "configured")
            self.assertEqual(st["ollama"]["model"], "qwen2.5:1.5b")

            chk = router.health_check("cerebras", api_key="")
            self.assertFalse(chk["ok"])
            self.assertEqual(chk["status"], "not_configured")

            ok, detail = check_provider_connection("Gemini", "")
            self.assertFalse(ok)
            self.assertIn("No API key", detail)

    def test_format_http_error(self) -> None:
        import urllib.error
        err = urllib.error.HTTPError("https://example.com", 401, "Unauthorized", {}, None)
        self.assertIn("401", _format_http_error(err))
        self.assertIn("Invalid API key", _format_http_error(err))

    def test_hindi_hinglish_wake_word_matching(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = JarvisConfig.from_env(Path(td), load_env=False)
            engine = VoiceEngine(cfg)
            self.assertTrue(engine.matches_wake_word("Hey Jarvis open Chrome"))
            self.assertTrue(engine.matches_wake_word("Suno Jarvis time kya hua"))
            self.assertTrue(engine.matches_wake_word("जार्विस समय बताओ"))
            self.assertFalse(engine.matches_wake_word("Good morning everyone"))

    def test_swarm_stops_on_confirmation_required(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = JarvisConfig.from_env(Path(td), load_env=False)
            router = LLMRouter(cfg)

            class FakeSkills:
                def list_skills(self):
                    return [{"name": "demo"}]

                def execute(self, skill, action, params, context=None):
                    return {"ok": False, "needs_confirmation": True, "error": "Confirmation required"}

            swarm = MultiAgentSwarm(router, FakeSkills())
            with patch.object(swarm.planner, "plan", return_value=[
                AgentStep(id=1, description="delete file", skill="demo", action="rm"),
                AgentStep(id=2, description="second step", skill="demo", action="next"),
            ]):
                res = swarm.run("delete file and then next")
            self.assertFalse(res["ok"])
            self.assertEqual(len(res["steps"]), 1)
            self.assertTrue(res["steps"][0].get("needs_confirmation"))

    def test_browser_extract_does_not_autoinstall(self) -> None:
        from core.desktop_automation import browser_extract_text
        # Confirm signature supports allow_install defaulting to False
        import inspect
        sig = inspect.signature(browser_extract_text)
        self.assertIn("allow_install", sig.parameters)
        self.assertFalse(sig.parameters["allow_install"].default)


if __name__ == "__main__":
    unittest.main()
