"""Tests for the 6 Marvel Iron-Man JARVIS upgrades."""
from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from config import JarvisConfig
from core.agent_loop import AutonomousAgentLoop
from core.background_workers import BackgroundWorkerPool
from core.brain import Brain
from core.hud import FloatingHUD
from core.memory_graph import PersonalMemoryGraph
from core.realtime_voice import RealtimeVoiceController, VoiceConfig
from core.reflex import ReflexEngine
from core.sound_cues import SoundCuePlayer, synthesize_cue
from core.voice import VoiceEngine, _PersistentWinAudioPlayer
from main import JarvisApp
from skills import workspace_skill


class TestMarvelJarvisUpgrades(unittest.TestCase):
    def test_sound_cues_synthesize_and_disable_safe(self):
        for kind in ("wake", "ack", "done", "error"):
            samples = synthesize_cue(kind, sample_rate=24000)
            self.assertGreater(len(samples), 1000)
        player = SoundCuePlayer(enabled=False)
        self.assertFalse(player.play("wake"))

    def test_voice_engine_prefetch_and_shutdown(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = JarvisConfig.from_env(Path(td))
            cfg.voice_enabled = True
            ve = VoiceEngine(cfg)
            self.assertIsInstance(ve._win_player, _PersistentWinAudioPlayer)
            ve.shutdown()
        # Piped hidden PowerShell on Windows must never call [Console]::KeyAvailable (throws IOException)
        voice_src = Path("core/voice.py").read_text(encoding="utf-8")
        self.assertNotIn("KeyAvailable", voice_src)

    def test_realtime_voice_hinglish_hindi_wake_words_and_chime(self):
        cues = []
        ctrl = RealtimeVoiceController(
            command_handler=lambda c: f"Handled: {c}",
            tts_speak=lambda _t: None,
            tts_stop=lambda: None,
            tts_is_speaking=lambda: False,
            config=VoiceConfig(enabled=True, wake_word="hey jarvis", follow_up_window_sec=10.0),
            sound_cue_fn=lambda kind: cues.append(kind),
        )
        # Single-breath Hinglish wake phrase
        ctrl._accept_transcript("suno jarvis time batao", 0.0)
        self.assertEqual(ctrl._commands.get_nowait(), "time batao")
        self.assertIn("wake", cues)
        self.assertIn("ack", cues)

        # Bare Hindi wake word triggers wake chime & extends follow-up window
        cues.clear()
        ctrl._accept_transcript("हे जार्विस", 0.0)
        self.assertIn("wake", cues)
        self.assertGreater(ctrl._follow_up_until, time.monotonic() + 5.0)

    def test_hud_holo_toast_queue_and_clean_idle_source(self):
        hud = FloatingHUD(enabled=True)
        hud._running = True
        hud.show_toast("Morning Protocol: 9:00 AM, 2 pending tasks.")
        self.assertEqual(hud._toast_queue.get_nowait(), "Morning Protocol: 9:00 AM, 2 pending tasks.")
        src = Path("core/hud.py").read_text(encoding="utf-8")
        self.assertIn("J.A.R.V.I.S  //  HOLO FEED", src)
        self.assertIn("_show_holo_card", src)

    def test_personal_memory_graph_persistence_and_secret_filter(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "jarvis.db"
            mg = PersonalMemoryGraph(db)
            self.assertTrue(mg.record_entity("project", "Jarvis-AI", metadata={"lang": "python"}))
            self.assertTrue(mg.record_entity("file", str(Path(td) / "report.md")))
            self.assertTrue(mg.record_relation("Jarvis-AI", "contains", str(Path(td) / "report.md")))
            # Secrets must never be stored
            self.assertFalse(mg.record_entity("note", "api_key=sk-1234567890secret"))

            recent = mg.recent_entities(limit=5)
            self.assertGreaterEqual(len(recent), 2)
            latest_file = mg.get_latest_by_kind("file")
            self.assertIsNotNone(latest_file)
            self.assertTrue(str(latest_file["name"]).endswith("report.md"))
            summary = mg.format_context_summary(limit=5)
            self.assertIn("Jarvis-AI", summary)
            self.assertNotIn("sk-1234567890", summary)

    def test_background_worker_pool_executes_and_notifies(self):
        done_evt = threading.Event()
        completed = []

        def on_done(job):
            completed.append(job)
            done_evt.set()

        pool = BackgroundWorkerPool(max_workers=2, on_complete=on_done)
        try:
            job = pool.submit(
                "Test Research",
                lambda: {"ok": True, "output": "Report saved to test.md"},
            )
            self.assertTrue(done_evt.wait(timeout=4.0))
            self.assertEqual(len(completed), 1)
            self.assertEqual(completed[0]["status"], "completed")
            self.assertIn("Report saved", str(completed[0]["output"]))
            fetched = pool.get_job(int(job["id"]))
            self.assertIsNotNone(fetched)
            self.assertEqual(fetched["status"], "completed")
            self.assertGreaterEqual(len(pool.list_jobs()), 1)
        finally:
            pool.shutdown()

    def test_agent_loop_sensitive_step_confirmation_gate_and_brain_approval(self):
        self.assertTrue(AutonomousAgentLoop.is_sensitive_step("ui_click", {"target": "Send Message"}))
        self.assertTrue(AutonomousAgentLoop.is_sensitive_step("ui_click", {"target": "Delete Account"}))
        self.assertTrue(AutonomousAgentLoop.is_sensitive_step("hotkey", {"keys": "alt+f4"}))
        self.assertFalse(AutonomousAgentLoop.is_sensitive_step("ui_click", {"target": "Search"}))

        with tempfile.TemporaryDirectory() as td:
            app = JarvisApp(base_dir=Path(td), headless=True)
            try:
                app.config.groq_api_key = "gsk_test_dummy_key_for_autopilot"
                fake_plan = '{"done": false, "action": "ui_click", "params": {"target": "Send"}, "reason": "Click Send button"}'
                fake_resp = SimpleNamespace(provider="groq", text=fake_plan, error="")
                with (
                    patch.object(app.llm, "generate", return_value=fake_resp),
                    patch("core.agent_loop.inspect_active_window_ui", return_value={"ok": True, "window": "WhatsApp", "elements": [{"name": "Send"}]}),
                    patch("core.agent_loop.click_ui_element", return_value={"ok": True, "clicked": "Send"}) as mock_click,
                ):
                    # Auto-escalates natural Hinglish/English UI goals without requiring "khud se"
                    self.assertTrue(Brain._is_autopilot_goal("WhatsApp me jaakar Send button par click karo"))
                    self.assertTrue(Brain._is_autopilot_goal("Notepad kholo aur hello type karo"))
                    self.assertTrue(Brain._is_autopilot_goal("Chrome kholo aur search bar par click karo"))
                    self.assertTrue(Brain._is_autopilot_goal("VS Code me error dekho aur fix karo"))
                    self.assertFalse(Brain._is_autopilot_goal("time batao"))
                    self.assertFalse(Brain._is_autopilot_goal("Chrome mat kholo"))
                    reply = app.handle_command("WhatsApp me jaakar Send button par click karo")
                    self.assertIn("Haan", reply)
                    self.assertIsNotNone(app.brain._pending_confirmation)
                    mock_click.assert_not_called()

                    # User says "Haan" -> executes the paused sensitive step!
                    confirm_reply = app.handle_command("Haan")
                    self.assertIn("Confirmed step complete", confirm_reply)
                    mock_click.assert_called_once_with("Send")
                    self.assertIsNone(app.brain._pending_confirmation)
            finally:
                app.shutdown()

    def test_workspace_skill_reflexes_and_dashboard_controls(self):
        rx = ReflexEngine()
        m1 = rx.match("morning protocol")
        self.assertIsNotNone(m1)
        self.assertEqual((m1.skill, m1.action), ("workspace_skill", "morning_protocol"))

        m2 = rx.match("background me Python AI agents par research karke report banao")
        self.assertIsNotNone(m2)
        self.assertEqual((m2.skill, m2.action), ("workspace_skill", "research_to_file"))

        m3 = rx.match("kal wali file kholo")
        self.assertIsNotNone(m3)
        self.assertEqual((m3.skill, m3.action), ("workspace_skill", "open_recent_project"))

        m4 = rx.match("git summary")
        self.assertIsNotNone(m4)
        self.assertEqual((m4.skill, m4.action), ("workspace_skill", "git_workspace_summary"))

        m5 = rx.match("background missions status")
        self.assertIsNotNone(m5)
        self.assertEqual((m5.skill, m5.action), ("workspace_skill", "list_background_missions"))

        env_backup = dict(os.environ)
        with tempfile.TemporaryDirectory() as td:
            skills_dst = Path(td) / "skills"
            skills_dst.mkdir(parents=True, exist_ok=True)
            (skills_dst / "workspace_skill.py").write_text(
                Path("skills/workspace_skill.py").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            app = JarvisApp(base_dir=Path(td), headless=True)
            try:
                # Morning protocol runs cleanly
                brief = app.handle_command("morning protocol")
                self.assertIn("baj rahe hain", brief)

                # Synchronous research_to_file writes a real report & records it in memory_graph
                with patch("skills.web_skill.search_web", return_value={"ok": True, "results": [{"title": "AI News", "snippet": "Fast local models.", "url": "https://example.com"}], "output": "AI News"}):
                    res = workspace_skill.research_to_file("Local AI", background=False, context=app._skill_context())
                self.assertTrue(res["ok"])
                report_path = Path(str(res["path"]))
                self.assertTrue(report_path.exists())
                self.assertIn("Local AI", report_path.read_text(encoding="utf-8"))

                # Recall recent project finds the just-created report!
                recalled = workspace_skill.open_recent_project(context=app._skill_context())
                self.assertTrue(recalled["ok"])
                self.assertEqual(Path(str(recalled["path"])), report_path)

                # Dashboard HTML includes Sci-Fi Sound Cues & Active Alarms/Background Missions
                html_page = app.dashboard._render_html()
                self.assertIn("Sci-Fi Sound Cues", html_page)
                self.assertIn("opt-sound_cues_enabled", html_page)
                self.assertIn("Active Alarms &amp; Background Missions", html_page)
                self.assertIn("saveSoundCues", html_page)

                # Saving sound_cues_enabled=False updates config & persists
                save_res = app._dashboard_save_settings({"prefs": {"sound_cues_enabled": False}})
                self.assertTrue(save_res["ok"])
                self.assertFalse(app.config.sound_cues_enabled)
                self.assertFalse(app.sound_cues.enabled)
            finally:
                app.shutdown()
                os.environ.clear()
                os.environ.update(env_backup)


if __name__ == "__main__":
    unittest.main()
