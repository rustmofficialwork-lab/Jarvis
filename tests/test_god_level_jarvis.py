"""Tests for God-Level JARVIS OS control, streaming voice, clipboard/window context, pronouns, persistent reminders & local file finder."""
from __future__ import annotations

import io
import json
import os
import shutil
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from config import JarvisConfig
from core.desktop_automation import close_application
from core.llm_clients import LLMResponse, LLMRouter
from core.realtime_voice import RealtimeVoiceController, VoiceConfig
from main import JarvisApp
from skills import files_skill, timer_skill

ROOT = Path(__file__).resolve().parent.parent


class TestGodLevelJarvis(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        shutil.copytree(ROOT / "skills", self.root / "skills")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_sse_streaming_emits_sentences_immediately_and_blocks_tool_json(self) -> None:
        cfg = JarvisConfig.from_env(self.root, load_env=False)
        cfg.groq_api_key = "gsk_stream_test"
        cfg.provider_order = ["groq", "offline"]
        router = LLMRouter(cfg)

        sse_lines = [
            b'data: {"choices":[{"delta":{"content":"First sentence ready! "}}]}\n',
            b'data: {"choices":[{"delta":{"content":"Second sentence follows."}}]}\n',
            b"data: [DONE]\n",
        ]

        class _FakeResp:
            def __enter__(self):
                return iter(sse_lines)

            def __exit__(self, *_a):
                return False

        emitted: list[str] = []
        with mock.patch("urllib.request.urlopen", return_value=_FakeResp()):
            res = router.generate_stream("hello", on_sentence=emitted.append)
        self.assertEqual(res.provider, "groq")
        self.assertEqual(len(emitted), 2)
        self.assertIn("First sentence ready!", emitted[0])
        self.assertIn("Second sentence follows.", emitted[1])

        # Tool-call JSON must NEVER be streamed aloud to TTS
        json_lines = [
            b'data: {"choices":[{"delta":{"content":"{\\"tool_call\\":{\\"skill\\":\\"web_skill\\",\\"action\\":\\"search_web\\",\\"params\\":{\\"query\\":\\"ai\\"}}}"}}]}\n',
            b"data: [DONE]\n",
        ]

        class _FakeJsonResp:
            def __enter__(self):
                return iter(json_lines)

            def __exit__(self, *_a):
                return False

        emitted_json: list[str] = []
        with mock.patch("urllib.request.urlopen", return_value=_FakeJsonResp()):
            res2 = router.generate_stream("search", use_cache=False, on_sentence=emitted_json.append)
        self.assertIn("tool_call", res2.text)
        self.assertEqual(emitted_json, [])

    def test_realtime_voice_streams_without_double_speaking(self) -> None:
        spoken: list[str] = []

        def _streaming_handler(cmd: str, on_stream_sentence=None) -> str:
            if on_stream_sentence:
                on_stream_sentence("Sentence one.")
                on_stream_sentence("Sentence two.")
            return "Sentence one. Sentence two."

        ctrl = RealtimeVoiceController(
            command_handler=_streaming_handler,
            tts_speak=spoken.append,
            config=VoiceConfig(enabled=False, follow_up_window_sec=0.0),
        )
        try:
            ctrl._enabled.set()
            ctrl._stop.clear()
            ctrl._commands.put("test streaming")
            orig_get = ctrl._commands.get
            calls = {"n": 0}

            def _get_once(block=True, timeout=None):
                calls["n"] += 1
                if calls["n"] == 1:
                    return orig_get(block=block, timeout=timeout)
                ctrl._stop.set()
                raise queue.Empty

            import queue
            ctrl._commands.get = _get_once  # type: ignore[method-assign]
            ctrl._command_loop()
        finally:
            ctrl.shutdown()

        # Must speak each streamed sentence exactly once (never repeated at the end)
        self.assertEqual(spoken, ["Sentence one.", "Sentence two."])

    def test_active_window_clipboard_intelligence_and_secret_redaction(self) -> None:
        app = JarvisApp(base_dir=self.root, headless=True)
        try:
            captured_prompts: list[str] = []

            def _fake_llm(prompt: str, **_kwargs) -> LLMResponse:
                captured_prompts.append(prompt)
                return LLMResponse(text="Ye TypeError missing import ki wajah se hai.", provider="groq", model="stub")

            app.llm.generate = _fake_llm  # type: ignore[method-assign]
            with mock.patch("core.desktop_automation.get_active_window_title", return_value="main.py - Visual Studio Code"), mock.patch(
                "core.desktop_automation.get_clipboard_text", return_value="TypeError: unsupported operand type"
            ):
                reply = app.handle_command("Is error ko fix karo")
            self.assertIn("TypeError", reply)
            self.assertTrue(any("Visual Studio Code" in p and "unsupported operand" in p for p in captured_prompts))

            # Sensitive clipboard content (passwords/API keys) must NEVER be sent to LLM
            captured_prompts.clear()
            with mock.patch("core.desktop_automation.get_active_window_title", return_value="Notepad"), mock.patch(
                "core.desktop_automation.get_clipboard_text", return_value="password=my_super_secret_999"
            ):
                app.handle_command("Isko explain karo")
            self.assertFalse(any("my_super_secret_999" in p for p in captured_prompts))

            # "ye copy karo" copies JARVIS's last reply to clipboard
            copied_vals: list[str] = []
            with mock.patch("core.desktop_automation.set_clipboard_text", side_effect=lambda t: (copied_vals.append(t) or {"ok": True, "output": "Clipboard par copy kar diya Boss."})):
                out = app.handle_command("ye copy karo")
            self.assertIn("copy", out.lower())
            self.assertTrue(len(copied_vals) == 1 and "TypeError" in copied_vals[0])
        finally:
            app.shutdown()

    def test_pronoun_memory_and_windows_controls_safety(self) -> None:
        # Protected Windows processes can NEVER be closed
        blocked = close_application("explorer.exe")
        self.assertFalse(blocked["ok"])
        self.assertIn("Safety block", str(blocked.get("error")))

        app = JarvisApp(base_dir=self.root, headless=True)
        try:
            # Verify reflex parsing for new OS, media, brightness, dictation, YouTube, and close commands
            self.assertEqual(app.reflex.match("pause karo").action, "media_control")
            self.assertEqual(app.reflex.match("next song").params["action"], "next")
            self.assertEqual(app.reflex.match("volume badhao").params["action"], "volume_up")
            self.assertEqual(app.reflex.match("brightness 70 kar do").params["level"], 70)
            self.assertEqual(app.reflex.match("window minimize karo").params["action"], "minimize")
            self.assertEqual(app.reflex.match("type karo: kal 10 baje meeting hai").params["text"], "kal 10 baje meeting hai")
            self.assertEqual(app.reflex.match("youtube par arijit singh chalao").params["query"], "arijit singh")
            self.assertEqual(app.reflex.match("chrome band karo").params["app"], "chrome")

            # Pronoun resolution: open notepad -> "usko band karo" resolves to "close notepad"
            app.brain._session_context["last_app"] = "notepad"
            self.assertEqual(app.brain._resolve_session_pronouns("usko band karo"), "close notepad")
            app.brain._session_context["last_youtube"] = "arijit singh"
            self.assertEqual(app.brain._resolve_session_pronouns("wahi dobara chalao"), "play arijit singh on youtube")
        finally:
            app.shutdown()

    def test_sqlite_persistent_reminders_and_local_file_finder(self) -> None:
        cfg = JarvisConfig.from_env(self.root, load_env=False)
        ctx = {"config": cfg, "voice": None}

        with mock.patch("skills.timer_skill.threading.Timer") as mock_timer:
            mock_timer.return_value = mock.MagicMock()
            res = timer_skill.set_reminder(120, "call client", context=ctx)
            self.assertTrue(res["ok"])
            self.assertIsNotNone(res.get("id"))

            # Verify persisted inside SQLite DB
            db_path = cfg.data_dir / "jarvis.db"
            self.assertTrue(db_path.exists())
            with sqlite3.connect(str(db_path)) as conn:
                rows = conn.execute("SELECT message, done FROM reminders").fetchall()
            self.assertEqual(rows, [("call client", 0)])

            # Simulate restart: restore_pending_reminders reloads and re-schedules from SQLite
            restored = timer_skill.restore_pending_reminders(context=ctx)
            self.assertEqual(restored, 1)

            listed = timer_skill.list_reminders(context=ctx)
            self.assertTrue(listed["ok"])
            self.assertIn("call client", str(listed["output"]))

        # Instant local file finder & latest download opener
        dl_dir = self.root / "Downloads"
        dl_dir.mkdir(parents=True, exist_ok=True)
        old_pdf = dl_dir / "old_resume_2025.pdf"
        old_pdf.write_text("old", encoding="utf-8")
        new_pdf = dl_dir / "final_resume_2027.pdf"
        new_pdf.write_text("new", encoding="utf-8")
        temp_dl = dl_dir / "downloading.crdownload"
        temp_dl.write_text("partial", encoding="utf-8")
        os.utime(old_pdf, (time.time() - 3600, time.time() - 3600))
        os.utime(new_pdf, (time.time(), time.time()))

        found = files_skill.find_user_file("resume pdf", open_file=False, roots=[str(dl_dir)])
        self.assertTrue(found["ok"])
        self.assertEqual(Path(str(found["path"])).name, "final_resume_2027.pdf")

        with mock.patch("skills.files_skill._open_local_path", return_value=True):
            latest = files_skill.open_latest_download(downloads_dir=str(dl_dir))
        self.assertTrue(latest["ok"])
        self.assertEqual(Path(str(latest["path"])).name, "final_resume_2027.pdf")


if __name__ == "__main__":
    unittest.main()
