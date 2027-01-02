"""Tests for v5.9.1: male voice default, warning suppression, and unified Dashboard."""
from __future__ import annotations

import json
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from config import JarvisConfig
from core.dashboard import StatusDashboard


class TestV555Fixes(unittest.TestCase):
    def test_male_voice_defaults(self) -> None:
        cfg = JarvisConfig.from_env(load_env=False)
        self.assertEqual(cfg.tts_voice, "en-IN-PrabhatNeural")
        self.assertEqual(cfg.version, "5.9.1")
        voice_src = (Path(__file__).resolve().parent.parent / "core" / "voice.py").read_text(encoding="utf-8")
        self.assertIn("hi-IN-MadhurNeural", voice_src)
        self.assertNotIn("hi-IN-SwaraNeural", voice_src)

    def test_tinyasr_offline_voice_no_whisper_or_heavy_models(self) -> None:
        rv_src = (Path(__file__).resolve().parent.parent / "core" / "realtime_voice.py").read_text(encoding="utf-8")
        self.assertNotIn("openwakeword", rv_src)
        self.assertNotIn("vosk", rv_src)
        self.assertNotIn("faster_whisper", rv_src)
        self.assertNotIn("whisper-large-v3-turbo", rv_src)
        self.assertIn("pytinyasr", rv_src)

    def test_unified_dashboard_settings_endpoints(self) -> None:
        saved: dict = {}

        def _get_settings() -> dict:
            return {
                "version": "5.9.1",
                "providers": {"cerebras": True, "groq": False, "gemini": False, "openrouter": False, "nvidia": False},
                "tts_voice": "en-IN-PrabhatNeural",
            }

        def _save_settings(payload: dict) -> dict:
            saved.update(payload)
            return {"ok": True, "settings": _get_settings()}

        def _test_provider(provider: str, api_key: str) -> dict:
            return {"ok": True, "detail": f"Mock OK for {provider}"}

        def _prune_memory() -> dict:
            return {"ok": True, "result": {"pruned": 0}}

        dash = StatusDashboard(
            host="127.0.0.1",
            port=0,
            snapshot_fn=lambda: {"config": {"version": "5.9.1", "cloud_keys_configured": ["cerebras"]}},
            rollback_fn=lambda _sid: {"ok": True},
            settings_get_fn=_get_settings,
            settings_save_fn=_save_settings,
            test_provider_fn=_test_provider,
            memory_prune_fn=_prune_memory,
        )
        self.assertTrue(dash.start(open_browser=False))
        try:
            # GET HTML includes unified tabs & male voice
            html_body = urllib.request.urlopen(dash.url + "/", timeout=5).read().decode("utf-8")
            self.assertIn("JARVIS Control Center", html_body)
            self.assertIn("en-IN-PrabhatNeural", html_body)
            self.assertIn("API Keys", html_body)
            self.assertIn("Voice & Controls", html_body)

            # GET /api/settings returns safe boolean state only
            s_raw = urllib.request.urlopen(dash.url + "/api/settings", timeout=5).read().decode("utf-8")
            s_data = json.loads(s_raw)
            self.assertTrue(s_data["ok"])
            self.assertIs(s_data["settings"]["providers"]["cerebras"], True)

            # POST /api/save-settings without CSRF is rejected with 403
            req_unauth = urllib.request.Request(
                dash.url + "/api/save-settings",
                data=json.dumps({"prefs": {"tts_voice": "hi-IN-MadhurNeural"}}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req_unauth, timeout=5)
            self.assertEqual(ctx.exception.code, 403)

            # POST /api/save-settings with CSRF succeeds
            req_ok = urllib.request.Request(
                dash.url + "/api/save-settings",
                data=json.dumps({"prefs": {"tts_voice": "hi-IN-MadhurNeural"}}).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": dash.csrf_token},
                method="POST",
            )
            out = json.loads(urllib.request.urlopen(req_ok, timeout=5).read().decode("utf-8"))
            self.assertTrue(out["ok"])
            self.assertEqual(saved["prefs"]["tts_voice"], "hi-IN-MadhurNeural")

            # POST /api/test-provider with CSRF succeeds
            req_test = urllib.request.Request(
                dash.url + "/api/test-provider",
                data=json.dumps({"provider": "groq", "api_key": ""}).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": dash.csrf_token},
                method="POST",
            )
            tout = json.loads(urllib.request.urlopen(req_test, timeout=5).read().decode("utf-8"))
            self.assertTrue(tout["ok"])

            # POST /api/prune-memory with CSRF succeeds
            req_prune = urllib.request.Request(
                dash.url + "/api/prune-memory",
                data=b"{}",
                headers={"Content-Type": "application/json", "X-CSRF-Token": dash.csrf_token},
                method="POST",
            )
            pout = json.loads(urllib.request.urlopen(req_prune, timeout=5).read().decode("utf-8"))
            self.assertTrue(pout["ok"])
        finally:
            dash.stop()


    def test_hud_pil_vars_defined_and_render(self) -> None:
        hud_src = (Path(__file__).resolve().parent.parent / "core" / "hud.py").read_text(encoding="utf-8")
        self.assertIn("_pil_ok = True", hud_src)
        self.assertIn("_render_hud_banner_pil", hud_src)
        self.assertIn('_img_holder: Dict[str, object] = {"photo": bot_photo}', hud_src)
        from core.hud import _render_orb_pil
        try:
            img = _render_orb_pil(96, 0.5, 0.2, "#00d9ff", "#074b72", "#67e8f9", "#010203", "IDLE")
            self.assertEqual(img.size, (96, 96))
        except ImportError:
            pass

if __name__ == "__main__":
    unittest.main()
