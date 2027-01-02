"""Regression tests for full-codebase JARVIS audit fixes."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import MagicMock, patch

from config import JarvisConfig
from core.desktop_automation import press_hotkey, type_text
from core.llm_clients import LLMRouter, _http_json
from core.secure_store import SecureCredentialStore
from main import JarvisApp
from skills import web_skill


class TestFullAuditFixes(unittest.TestCase):
    def test_desktop_automation_exports_type_text_and_press_hotkey(self) -> None:
        self.assertTrue(callable(type_text))
        self.assertTrue(callable(press_hotkey))
        self.assertFalse(press_hotkey("")["ok"])

    def test_http_json_includes_user_agent(self) -> None:
        captured_headers = {}

        class _FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b'{"ok": true}'

        def _fake_urlopen(req, timeout=30):
            captured_headers.update({k.lower(): v for k, v in req.header_items()})
            return _FakeResp()

        with patch("core.llm_clients.urllib.request.urlopen", side_effect=_fake_urlopen):
            out = _http_json("https://api.groq.com/openai/v1/chat/completions", {"x": 1}, {"Authorization": "Bearer k"})
        self.assertEqual(out, {"ok": True})
        self.assertIn("jarvis-desktop", captured_headers.get("user-agent", "").lower())

    def test_generate_stream_uses_groq_even_when_gemini_unconfigured_for_coding(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = JarvisConfig(base_dir=Path(td))
            cfg.gemini_api_key = ""
            cfg.groq_api_key = "gsk-stream-test"
            router = LLMRouter(cfg)

            sentences = []
            with patch.object(router, "_stream_openai_compatible", return_value=("Streamed code fix.", "llama-3.3-70b-versatile")) as mock_stream:
                res = router.generate_stream(
                    "Fix this python bug in my code",
                    tier="pro",
                    task_type="coding",
                    on_sentence=sentences.append,
                )
            mock_stream.assert_called_once()
            self.assertEqual(res.provider, "groq")
            self.assertEqual(res.text, "Streamed code fix.")

    def test_config_restores_key_from_secure_store_when_env_missing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            store = SecureCredentialStore(root, prefer_keyring=False)
            store.set_secret("GROQ_API_KEY", "gsk-vault-restored-9999", mirror_env=False)
            saved = os.environ.pop("GROQ_API_KEY", None)
            try:
                with patch("core.secure_store.SecureCredentialStore.__init__", wraps=SecureCredentialStore.__init__):
                    with patch.object(SecureCredentialStore, "get_secret", side_effect=lambda k, d="": "gsk-vault-restored-9999" if k == "GROQ_API_KEY" else d):
                        cfg = JarvisConfig.from_env(root, load_env=True)
                self.assertEqual(cfg.groq_api_key, "gsk-vault-restored-9999")
            finally:
                os.environ.pop("GROQ_API_KEY", None)
                if saved is not None:
                    os.environ["GROQ_API_KEY"] = saved

    def test_dashboard_live_http_api_key_save_rejects_bullets_and_preserves_saved_key(self) -> None:
        prev_groq = os.environ.get("GROQ_API_KEY")
        with tempfile.TemporaryDirectory() as td:
            app = JarvisApp(headless=True, base_dir=Path(td))
            app.dashboard.port = 0
            try:
                started = app.dashboard.start(open_browser=False)
                self.assertTrue(started)
                base = app.dashboard.url
                csrf = app.dashboard.csrf_token

                # 1. Save a real key via POST /api/save-settings
                req = urllib.request.Request(
                    f"{base}/api/save-settings",
                    data=json.dumps({"keys": {"groq": "gsk_live_test_123456"}}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=5) as r:
                    body = json.loads(r.read().decode("utf-8"))
                self.assertTrue(body["ok"])
                self.assertEqual(app.config.groq_api_key, "gsk_live_test_123456")

                # 2. Attempting to save masked bullet string must NOT overwrite the real saved key
                req2 = urllib.request.Request(
                    f"{base}/api/save-settings",
                    data=json.dumps({"keys": {"groq": "••••••••3456"}}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
                    method="POST",
                )
                with urllib.request.urlopen(req2, timeout=5) as r2:
                    body2 = json.loads(r2.read().decode("utf-8"))
                self.assertTrue(body2["ok"])
                self.assertEqual(app.config.groq_api_key, "gsk_live_test_123456")

                # 3. GET / renders masked key cleanly without el.select() paste-merge bug
                with urllib.request.urlopen(f"{base}/", timeout=5) as r3:
                    html_page = r3.read().decode("utf-8")
                self.assertIn("data-masked=\"1\"", html_page)
                self.assertNotIn("el.select()", html_page)
            finally:
                app.shutdown()
                if prev_groq is None:
                    os.environ.pop("GROQ_API_KEY", None)
                else:
                    os.environ["GROQ_API_KEY"] = prev_groq

    def test_web_search_falls_back_to_ddg_json_when_html_empty(self) -> None:
        with patch("core.http_client.request_text", return_value="<html>no results</html>"), \
             patch("core.http_client.request_json", return_value={
                 "Heading": "Python",
                 "AbstractText": "Python is a high-level programming language.",
                 "AbstractURL": "https://www.python.org",
                 "RelatedTopics": [],
             }):
            res = web_skill.search_web("Python")
        self.assertTrue(res["ok"])
        self.assertEqual(len(res["results"]), 1)
        self.assertIn("programming language", res["output"])


if __name__ == "__main__":
    unittest.main()
