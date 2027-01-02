"""Automated tests for the 5 real-world Windows polish upgrades (v5.9.1-release19)."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

from core.realtime_voice import RealtimeVoiceController, VoiceConfig
from core.reflex import ReflexEngine
from core.win_startup import resolve_launch_command, set_startup_enabled
from main import JarvisApp
from skills import comms_skill
from updater import check_for_update, parse_release_version


class TestPolishV19Upgrades(unittest.TestCase):
    def test_1_windows_startup_helper_and_launch_command(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "JARVIS-Launcher.exe").write_bytes(b"MZ")
            cmd = resolve_launch_command(root)
            self.assertIn("JARVIS-Launcher.exe", cmd)
            res = set_startup_enabled(True, base_dir=root)
            self.assertTrue(res["ok"])
            self.assertTrue(res["enabled"])

    def test_2_mic_device_picker_and_resolution(self):
        fake_devs = [
            {"name": "Built-in Mic", "max_input_channels": 2},
            {"name": "Speakers Only", "max_input_channels": 0},
            {"name": "USB Headset Mic", "max_input_channels": 1},
        ]
        with patch("core.realtime_voice.sd") as mock_sd:
            mock_sd.query_devices.return_value = fake_devs
            mock_sd.default.device = (0, 1)
            listed = RealtimeVoiceController.list_input_devices()
            self.assertEqual(len(listed), 2)
            self.assertEqual(listed[0]["name"], "Built-in Mic")
            self.assertTrue(listed[0]["is_default"])
            self.assertEqual(listed[1]["index"], 2)

            ctrl = RealtimeVoiceController(
                command_handler=lambda c: c,
                config=VoiceConfig(enabled=False, input_device="USB Headset"),
            )
            self.assertEqual(ctrl._resolve_input_device(), 2)
            ctrl.cfg.input_device = "0"
            self.assertEqual(ctrl._resolve_input_device(), 0)
            ctrl.cfg.input_device = ""
            self.assertIsNone(ctrl._resolve_input_device())

    def test_3_voice_contacts_book_for_whatsapp_and_email(self):
        rx = ReflexEngine()
        m1 = rx.match("Papa ka number 9876543210 save karo")
        self.assertIsNotNone(m1)
        self.assertEqual((m1.skill, m1.action), ("comms_skill", "save_contact"))
        self.assertEqual(m1.params["name"], "Papa")

        m2 = rx.match("Rahul ka email rahul@example.com save karo")
        self.assertIsNotNone(m2)
        self.assertEqual((m2.skill, m2.action), ("comms_skill", "save_contact"))
        self.assertEqual(m2.params["email_addr"], "rahul@example.com")

        m3 = rx.match("mere saved contacts batao")
        self.assertIsNotNone(m3)
        self.assertEqual((m3.skill, m3.action), ("comms_skill", "list_contacts"))

        with tempfile.TemporaryDirectory() as td:
            skills_dst = Path(td) / "skills"
            skills_dst.mkdir(parents=True, exist_ok=True)
            (skills_dst / "comms_skill.py").write_text(
                Path("skills/comms_skill.py").read_text(encoding="utf-8"), encoding="utf-8"
            )
            app = JarvisApp(base_dir=Path(td), headless=True)
            try:
                r_phone = app.handle_command("Papa ka number 9876543210 save karo")
                self.assertIn("9876543210", r_phone)
                r_mail = app.handle_command("Rahul ka email rahul@example.com save karo")
                self.assertIn("rahul@example.com", r_mail)
                r_list = app.handle_command("mere saved contacts batao")
                self.assertIn("Papa", r_list)
                self.assertIn("Rahul", r_list)

                # Saved email contact resolves automatically when calling send_email with contact name!
                em_res = comms_skill.send_email("Rahul", "Hello", "Test body", confirmed=False, context=app._skill_context())
                self.assertTrue(em_res["ok"])
                self.assertTrue(em_res["needs_confirmation"])
                self.assertIn("rahul@example.com", str(em_res["output"]))
            finally:
                app.shutdown()

    def test_4_release_tag_updater_comparison_and_exe_links(self):
        self.assertGreater(parse_release_version("v5.9.1-release20"), parse_release_version("v5.9.1-release19"))
        self.assertEqual(parse_release_version("v5.9.1-release19"), (5, 9, 1, 19))

        fake_payload = json.dumps({
            "tag_name": "v5.9.1-release25",
            "html_url": "https://github.com/rustmofficialwork-lab/Jarvis/releases/tag/v5.9.1-release25",
            "body": "Release notes",
            "assets": [
                {"name": "JARVIS-Setup.exe", "browser_download_url": "https://example.com/JARVIS-Setup.exe"},
                {"name": "JARVIS-Launcher.exe", "browser_download_url": "https://example.com/JARVIS-Launcher.exe"},
            ],
        }).encode("utf-8")

        class _FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return fake_payload

        with patch("urllib.request.urlopen", return_value=_FakeResp()):
            res = check_for_update("rustmofficialwork-lab/Jarvis", current_version="v5.9.1-release19")
        self.assertTrue(res["ok"])
        self.assertTrue(res["update_available"])
        self.assertEqual(res["setup_exe_url"], "https://example.com/JARVIS-Setup.exe")

    def test_5_dashboard_chat_mic_startup_voice_test_and_update_endpoints(self):
        env_backup = dict(os.environ)
        with tempfile.TemporaryDirectory() as td:
            app = JarvisApp(base_dir=Path(td), headless=True)
            app.dashboard.port = 0
            try:
                html_page = app.dashboard._render_html()
                self.assertIn("Command / Chat", html_page)
                self.assertIn("Silent Command / Text Chat", html_page)
                self.assertIn("Start with Windows", html_page)
                self.assertIn("Microphone Device", html_page)
                self.assertIn("Test Voice", html_page)
                self.assertIn("Check Updates", html_page)

                # Save mic device & start_with_windows
                sv = app._dashboard_save_settings({"prefs": {"voice_input_device": "2", "start_with_windows": True}})
                self.assertTrue(sv["ok"])
                self.assertEqual(app.config.voice_input_device, "2")
                self.assertEqual(app.voice_ctrl.cfg.input_device, "2")
                self.assertTrue(app.config.start_with_windows)

                # Live HTTP test for /api/test-voice, /api/check-update, /api/chat
                self.assertTrue(app.dashboard.start(open_browser=False))
                base_url = app.dashboard.url
                headers = {"Content-Type": "application/json", "X-CSRF-Token": app.dashboard.csrf_token}

                req1 = urllib.request.Request(f"{base_url}/api/test-voice", data=b"{}", headers=headers, method="POST")
                with urllib.request.urlopen(req1, timeout=4) as r1:
                    d1 = json.loads(r1.read().decode("utf-8"))
                self.assertTrue(d1["ok"])

                with patch("main.check_for_update", return_value={"ok": True, "update_available": False, "latest_tag": "v5.9.1-release19"}):
                    req2 = urllib.request.Request(f"{base_url}/api/check-update", data=b"{}", headers=headers, method="POST")
                    with urllib.request.urlopen(req2, timeout=4) as r2:
                        d2 = json.loads(r2.read().decode("utf-8"))
                self.assertTrue(d2["ok"])
                self.assertFalse(d2["update_available"])

                req3 = urllib.request.Request(
                    f"{base_url}/api/chat",
                    data=json.dumps({"message": "status"}).encode("utf-8"),
                    headers=headers,
                    method="POST",
                )
                with urllib.request.urlopen(req3, timeout=4) as r3:
                    d3 = json.loads(r3.read().decode("utf-8"))
                self.assertTrue(d3["ok"])
                self.assertIn("config", d3["reply"])
            finally:
                app.shutdown()
                os.environ.clear()
                os.environ.update(env_backup)

    def test_hinglish_routine_word_order_and_mic_hotswitch(self) -> None:
        from core.routines import parse_routine_creation_command
        from main import JarvisApp

        # Both Hinglish word orders must parse cleanly
        parsed1 = parse_routine_creation_command("jab main bolu test mode tab time batao")
        self.assertIsNotNone(parsed1)
        self.assertEqual(parsed1[0].lower(), "test mode")
        self.assertEqual(parsed1[1], ["time batao"])

        parsed2 = parse_routine_creation_command("jab main bolu ki chill mode toh chrome kholo aur volume 30 karo")
        self.assertIsNotNone(parsed2)
        self.assertEqual(parsed2[0].lower(), "chill mode")
        self.assertEqual(len(parsed2[1]), 2)

        # Live mic device switch must restart an active voice stream
        env_backup = dict(os.environ)
        with tempfile.TemporaryDirectory() as td:
            app = JarvisApp(base_dir=Path(td), headless=True)
            try:
                with patch.object(app.voice_ctrl, "get_status", return_value={"enabled": True}), \
                     patch.object(app.voice_ctrl, "disable_listening") as mock_dis, \
                     patch.object(app.voice_ctrl, "enable_listening") as mock_en:
                    app.config.voice_input_device = "USB Headset Mic"
                    app.reload_runtime_config()
                    mock_dis.assert_called_once()
                    mock_en.assert_called_once()
            finally:
                app.shutdown()
                os.environ.clear()
                os.environ.update(env_backup)


if __name__ == "__main__":
    unittest.main()
