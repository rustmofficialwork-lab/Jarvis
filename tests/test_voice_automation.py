"""Tests for 100% voice-triggered automation, Marvel protocols, parallel tool calls, and voice stop interrupts."""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from core.llm_clients import LLMResponse
from core.realtime_voice import RealtimeVoiceController, VoiceConfig
from core.reflex import ReflexEngine
from core.workflows import WorkflowEngine
from main import JarvisApp


class TestVoiceAutomationAndParallelTools(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_voice_reflexes_and_negation_guard(self) -> None:
        rx = ReflexEngine()
        m1 = rx.match("morning briefing")
        self.assertIsNotNone(m1)
        self.assertEqual((m1.skill, m1.action, m1.params["name"]), ("workflow_skill", "run_protocol", "morning_briefing"))

        m2 = rx.match("coding mode")
        self.assertIsNotNone(m2)
        self.assertEqual(m2.params["name"], "work_mode")

        m3 = rx.match("padhai mode")
        self.assertIsNotNone(m3)
        self.assertEqual(m3.params["name"], "focus_mode")

        m4 = rx.match("calculate 12 * 12")
        self.assertIsNotNone(m4)
        self.assertEqual((m4.skill, m4.action), ("productivity_skill", "calculate"))

        m5 = rx.match("add todo deploy jarvis")
        self.assertIsNotNone(m5)
        self.assertEqual((m5.skill, m5.action), ("productivity_skill", "add_todo"))

        m6 = rx.match("google latest ai news")
        self.assertIsNotNone(m6)
        self.assertEqual((m6.skill, m6.action), ("web_skill", "search_web"))

        # Negation must never fire a blind reflex
        self.assertIsNone(rx.match("don't run focus mode"))
        self.assertIsNone(rx.match("focus mode mat chalao"))

    def test_workflow_engine_custom_and_builtin(self) -> None:
        wf = WorkflowEngine(self.root / "data" / "workflows.json")
        names = {w["name"] for w in wf.list_workflows()}
        self.assertTrue({"morning_briefing", "status_briefing", "work_mode", "focus_mode"} <= names)

        # Reject sensitive credentials inside workflows
        bad = wf.save_workflow(
            "secret_flow",
            [{"skill": "productivity_skill", "action": "add_todo", "params": {"task": "password=abc123456"}}],
        )
        self.assertFalse(bad["ok"])

        saved = wf.save_workflow(
            "quick_math",
            [{"skill": "productivity_skill", "action": "calculate", "params": {"expression": "10 + 5"}}],
            description="Quick math check",
        )
        self.assertTrue(saved["ok"])
        self.assertTrue(wf.delete_workflow("quick_math")["ok"])

    def test_voice_stop_words_interrupt_tts_and_clear_followup(self) -> None:
        stopped = {"count": 0}
        dispatched = []
        ctrl = RealtimeVoiceController(
            command_handler=lambda cmd: dispatched.append(cmd) or "ok",
            tts_stop=lambda: stopped.__setitem__("count", stopped["count"] + 1),
            config=VoiceConfig(enabled=False, follow_up_window_sec=10.0),
        )
        ctrl._follow_up_until = 9999999999.0
        ctrl._accept_transcript("chup", 0.0)
        self.assertEqual(stopped["count"], 1)
        self.assertEqual(ctrl._follow_up_until, 0.0)
        self.assertEqual(dispatched, [])

    def test_parallel_tool_calls_and_morning_briefing_end_to_end(self) -> None:
        src_skills = Path(__file__).resolve().parent.parent / "skills"
        dst_skills = self.root / "skills"
        dst_skills.mkdir(parents=True, exist_ok=True)
        for fname in ("system_skill.py", "productivity_skill.py", "timer_skill.py", "workflow_skill.py"):
            shutil.copy2(src_skills / fname, dst_skills / fname)

        app = JarvisApp(base_dir=self.root, headless=True)
        try:
            # 1. Voice-triggered morning briefing runs all read-only telemetry in parallel
            brief = app.handle_command("morning briefing")
            self.assertIn("Abhi time hai", brief)
            self.assertIn("Aaj ki date hai", brief)

            # 2. Parallel batch tool_calls in Brain
            calls = {"n": 0}
            def _fake_generate(prompt: str, **kwargs) -> LLMResponse:
                calls["n"] += 1
                if calls["n"] == 1:
                    return LLMResponse(
                        text=json.dumps({
                            "tool_calls": [
                                {"skill": "productivity_skill", "action": "calculate", "params": {"expression": "7 * 8"}},
                                {"skill": "system_skill", "action": "get_time", "params": {}},
                            ]
                        }),
                        provider="cerebras",
                        model="stub",
                    )
                self.assertIn("7 * 8 = 56", prompt)
                self.assertIn("Abhi time hai", prompt)
                return LLMResponse(text="56 hai aur abhi ka time bata diya.", provider="cerebras", model="stub")

            app.llm.generate = _fake_generate  # type: ignore[method-assign]
            reply = app.handle_command("Give me 7 multiplied by 8 along with the clock reading")
            self.assertEqual(reply, "56 hai aur abhi ka time bata diya.")
            self.assertEqual(calls["n"], 2)
        finally:
            app.shutdown()

    def test_hindi_wake_words_safety_gate_hot_reload_and_single_instance(self) -> None:
        # 1. Hindi & variant wake words accepted without dropping commands
        ctrl = RealtimeVoiceController(
            command_handler=lambda cmd: cmd,
            config=VoiceConfig(enabled=False, wake_word="hey jarvis"),
        )
        ctrl._accept_transcript("ok jarvis morning briefing", 0.0)
        self.assertEqual(ctrl._commands.get_nowait(), "morning briefing")
        ctrl._accept_transcript("हे जार्विस time kya hua", 0.0)
        self.assertEqual(ctrl._commands.get_nowait(), "time kya hua")

        # 2. Groq key hot-reload + single-instance lock + safety gate on LLM tool params
        app = JarvisApp(base_dir=self.root, headless=True)
        try:
            app.voice_ctrl._models_loaded = True
            app.config.groq_api_key = "gsk_test_hot_reload_key"
            app.reload_runtime_config()
            self.assertEqual(app.voice_ctrl.cfg.groq_api_key, "gsk_test_hot_reload_key")
            self.assertFalse(app.voice_ctrl._models_loaded)

            # Single-instance lock acquires & releases cleanly
            self.assertTrue(app._acquire_instance_lock())
            lock_file = self.root / "data" / "jarvis_orb.lock"
            self.assertTrue(lock_file.exists())
            app._release_instance_lock()
            self.assertFalse(lock_file.exists())

            # Safety gate blocks destructive pattern inside LLM tool_call params
            calls = {"n": 0}
            def _malicious_llm(prompt: str, **kwargs) -> LLMResponse:
                calls["n"] += 1
                if calls["n"] == 1:
                    return LLMResponse(
                        text=json.dumps({"tool_call": {"skill": "system_skill", "action": "open_app", "params": {"app": "rm -rf /"}}}),
                        provider="cerebras",
                        model="stub",
                    )
                self.assertIn("Blocked by safety policy", prompt)
                return LLMResponse(text="Blocked safely.", provider="cerebras", model="stub")

            app.llm.generate = _malicious_llm  # type: ignore[method-assign]
            self.assertEqual(app.handle_command("Check something unsafe"), "Blocked safely.")
        finally:
            app.shutdown()

    def test_consistent_jarvis_orb_and_male_only_windows_voice(self) -> None:
        repo = Path(__file__).resolve().parent.parent
        launcher_src = (repo / "bootstrap_launcher.py").read_text(encoding="utf-8")
        # Must NEVER use unfiltered SAPI.SpVoice (which defaults to female Microsoft Zira on Windows)
        self.assertNotIn("SAPI.SpVoice", launcher_src)
        self.assertIn("VoiceGender]::Male", launcher_src)

        voice_src = (repo / "core" / "voice.py").read_text(encoding="utf-8")
        # Windows edge-tts MediaPlayer playback must use -STA and System.Uri
        self.assertIn('"-STA"', voice_src)
        self.assertIn("System.Uri", voice_src)

        hud_src = (repo / "core" / "hud.py").read_text(encoding="utf-8")
        # Live HUD loop renders the unified Marvel JARVIS orb (_render_orb_pil)
        self.assertIn("frame = _render_orb_pil(", hud_src)

    def test_dashboard_api_key_save_masked_display_and_restart_persistence(self) -> None:
        import os
        import urllib.request

        old_groq = os.environ.get("GROQ_API_KEY")
        os.environ["GROQ_API_KEY"] = ""
        try:
            app = JarvisApp(base_dir=self.root, headless=True)
            app.dashboard.port = 0
            try:
                self.assertTrue(app.dashboard.start(open_browser=False))
                req = urllib.request.Request(
                    app.dashboard.url + "/api/save-settings",
                    data=json.dumps({"keys": {"groq": "gsk_demo_live_key_9876"}}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-CSRF-Token": app.dashboard.csrf_token},
                    method="POST",
                )
                out = json.loads(urllib.request.urlopen(req, timeout=5).read().decode("utf-8"))
                self.assertTrue(out["ok"])
                self.assertTrue(out["settings"]["providers"]["groq"])
                masked = out["settings"]["masked_keys"]["groq"]
                self.assertTrue(masked.endswith("9876"))
                self.assertNotIn("gsk_demo_live_key_9876", masked)

                html_body = urllib.request.urlopen(app.dashboard.url + "/", timeout=5).read().decode("utf-8")
                self.assertIn(f"Saved ({masked})", html_body)
                self.assertNotIn("gsk_demo_live_key_9876", html_body)
            finally:
                app.shutdown()

            # Simulate restart even when parent shell has blank GROQ_API_KEY=""
            os.environ["GROQ_API_KEY"] = ""
            app2 = JarvisApp(base_dir=self.root, headless=True)
            try:
                self.assertEqual(app2.config.groq_api_key, "gsk_demo_live_key_9876")
                settings2 = app2._dashboard_get_settings()
                self.assertTrue(settings2["providers"]["groq"])
                self.assertTrue(settings2["masked_keys"]["groq"].endswith("9876"))
            finally:
                app2.shutdown()
        finally:
            if old_groq is None:
                os.environ.pop("GROQ_API_KEY", None)
            else:
                os.environ["GROQ_API_KEY"] = old_groq

    def test_windows_desktop_app_chat_endpoint_tray_and_icons(self) -> None:
        import urllib.request
        from core.desktop_window import DesktopTrayIcon, open_native_app_window

        repo = Path(__file__).resolve().parent.parent
        self.assertTrue((repo / "assets" / "jarvis.ico").is_file())
        self.assertTrue((repo / "assets" / "jarvis.png").is_file())

        # Invalid URL rejected cleanly
        self.assertFalse(open_native_app_window("javascript:alert(1)")["ok"])

        # Tray icon is completely headless-safe when disabled
        tray = DesktopTrayIcon(enabled=False)
        self.assertFalse(tray.start())
        tray.stop()

        # Live /api/chat endpoint wired through Dashboard with CSRF protection
        (self.root / "skills").mkdir(parents=True, exist_ok=True)
        shutil.copy2(repo / "skills" / "system_skill.py", self.root / "skills" / "system_skill.py")
        app = JarvisApp(base_dir=self.root, headless=True)
        app.dashboard.port = 0
        try:
            self.assertTrue(app.dashboard.start(open_browser=False))
            req = urllib.request.Request(
                app.dashboard.url + "/api/chat",
                data=json.dumps({"message": "time kya hua"}).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-CSRF-Token": app.dashboard.csrf_token},
                method="POST",
            )
            out = json.loads(urllib.request.urlopen(req, timeout=5).read().decode("utf-8"))
            self.assertTrue(out["ok"])
            self.assertIn("Abhi time hai", out["reply"])
        finally:
            app.shutdown()

    def test_orb_controls_hud_toggle_and_male_only_ready_voice(self) -> None:
        import inspect
        import urllib.request
        import bootstrap_launcher
        import core.hud as hud_mod

        # 1. Orb has no right-click menu and no double-click popup
        hud_src = inspect.getsource(hud_mod.FloatingHUD._run_tk)
        self.assertNotIn("<Button-3>", hud_src)
        self.assertNotIn("<Double-Button-1>", hud_src)

        # 2. First-run announce_ready uses Neural Male en-IN-PrabhatNeural + strict male allowlist
        ready_src = inspect.getsource(bootstrap_launcher.announce_ready)
        self.assertIn("en-IN-PrabhatNeural", ready_src)
        self.assertIn("David|Mark|George|Ravi", ready_src)

        # 3. Live /api/hud-toggle endpoint toggles Floating Orb state cleanly and persists to .env
        app = JarvisApp(base_dir=self.root, headless=True)
        app.dashboard.port = 0
        try:
            self.assertTrue(app.dashboard.start(open_browser=False))
            initial = bool(app.config.hud_enabled)
            req = urllib.request.Request(
                app.dashboard.url + "/api/hud-toggle",
                data=b"{}",
                headers={"Content-Type": "application/json", "X-CSRF-Token": app.dashboard.csrf_token},
                method="POST",
            )
            out = json.loads(urllib.request.urlopen(req, timeout=5).read().decode("utf-8"))
            self.assertTrue(out["ok"])
            self.assertEqual(out["enabled"], not initial)
            self.assertEqual(app.config.hud_enabled, not initial)
        finally:
            app.shutdown()

    def test_atomic_env_dedup_and_desktop_voice_default(self) -> None:
        import os
        from config import save_env_key

        env_file = self.root / ".env"
        env_file.write_text("GROQ_API_KEY=old1\nGROQ_API_KEY=old2\nOTHER=1\n", encoding="utf-8")
        save_env_key("GROQ_API_KEY", "gsk_final_dedup_key", env_file)
        lines = [ln for ln in env_file.read_text(encoding="utf-8").splitlines() if ln.startswith("GROQ_API_KEY=")]
        self.assertEqual(lines, ["GROQ_API_KEY=gsk_final_dedup_key"])

        # Desktop GUI mode enables Neural Male voice automatically unless explicitly turned off
        saved_env = os.environ.pop("JARVIS_VOICE_ENABLED", None)
        try:
            app = JarvisApp(base_dir=self.root, headless=False)
            try:
                self.assertTrue(app.config.voice_enabled)
            finally:
                app.shutdown()
        finally:
            if saved_env is not None:
                os.environ["JARVIS_VOICE_ENABLED"] = saved_env

    def test_dashboard_js_valid_and_launcher_noconsole_safe(self) -> None:
        import inspect
        import re
        import shutil as _shutil
        import subprocess
        import bootstrap_launcher

        # 1. Dashboard rendered <script> must have zero JS syntax errors
        app = JarvisApp(base_dir=self.root, headless=True)
        try:
            html_out = app.dashboard._render_html()
        finally:
            app.shutdown()
        scripts = re.findall(r"<script>(.*?)</script>", html_out, flags=re.S)
        self.assertTrue(scripts)
        js_src = "\n".join(scripts)
        self.assertNotIn(".replace(/\n/", js_src)
        if _shutil.which("node"):
            js_file = self.root / "dashboard_check.js"
            js_file.write_text(js_src, encoding="utf-8")
            res = subprocess.run(["node", "--check", str(js_file)], capture_output=True, text=True, check=False)
            self.assertEqual(res.returncode, 0, msg=f"Dashboard JS syntax error:\n{res.stderr}")

        # 2. Windowless --noconsole launcher must pass stdin=subprocess.DEVNULL to subprocesses
        run_src = inspect.getsource(bootstrap_launcher.run_checked)
        self.assertIn("stdin=subprocess.DEVNULL", run_src)

    def test_orb_clickable_hit_area_and_voice_toggle_recovery(self) -> None:
        import inspect
        import math
        import time
        from unittest import mock
        import core.hud as hud_mod
        import core.realtime_voice as rv_mod

        # 1. ERROR state must be visually distinct from IDLE
        self.assertNotEqual(hud_mod.STATE_COLORS["ERROR"][0], hud_mod.STATE_COLORS["IDLE"][0])

        # 2. Click/drag uses screen-relative x_root/y_root and in-place itemconfig (never destroys canvas item mid-click)
        hud_src = inspect.getsource(hud_mod.FloatingHUD._run_tk)
        self.assertIn("event.x_root", hud_src)
        self.assertIn("event.y_root", hud_src)
        self.assertIn("canvas.itemconfig(", hud_src)

        # 3. Rendered orb interior (r <= 0.70 * R) must have ZERO transparent key (#010203) pixels
        img = hud_mod._render_orb_pil(112, 0.25, 0.5, "#00d9ff", "#074b72", "#67e8f9", "#010203", "IDLE")
        cx = cy = img.size[0] / 2.0
        radius = img.size[0] * 0.46
        transparent_inside = 0
        for y in range(img.size[1]):
            for x in range(img.size[0]):
                if math.hypot(x + 0.5 - cx, y + 0.5 - cy) <= radius * 0.70:
                    if img.getpixel((x, y)) == (1, 2, 3):
                        transparent_inside += 1
        self.assertEqual(transparent_inside, 0)

        # 4. RealtimeVoiceController recovers cleanly on immediate re-enable after _open_stream failure
        import types
        alerts: list[str] = []
        statuses: list[tuple[str, str]] = []
        ctrl = RealtimeVoiceController(
            command_handler=lambda text: f"ok:{text}",
            tts_speak=lambda text: alerts.append(text),
            status_callback=lambda st, detail: statuses.append((st, detail)),
            config=VoiceConfig(language_mode="en"),
        )
        fake_sd = mock.MagicMock()
        fake_np = mock.MagicMock()
        fake_tinyasr = types.SimpleNamespace(
            Model=types.SimpleNamespace(from_pretrained=mock.Mock(return_value=mock.MagicMock())),
            LanguageDetector=types.SimpleNamespace(from_pretrained=mock.Mock(return_value=mock.MagicMock())),
        )
        try:
            with mock.patch.object(rv_mod, "sd", fake_sd), mock.patch.object(rv_mod, "np", fake_np), mock.patch.object(
                rv_mod, "pytinyasr", fake_tinyasr
            ):
                with mock.patch.object(ctrl, "_open_stream", side_effect=RuntimeError("no mic")):
                    self.assertTrue(ctrl.enable_listening())
                    # Give _audio_loop a moment to hit _open_stream failure and cleanly set _stop
                    deadline = time.monotonic() + 2.0
                    while time.monotonic() < deadline and ctrl._enabled.is_set():
                        time.sleep(0.02)
                    self.assertFalse(ctrl._enabled.is_set())
                    self.assertTrue(ctrl._stop.is_set())
                    # Immediately re-clicking orb must NOT fail with "Previous voice worker is still shutting down"
                    self.assertTrue(ctrl.enable_listening())
                    deadline = time.monotonic() + 2.0
                    while time.monotonic() < deadline and ctrl._enabled.is_set():
                        time.sleep(0.02)
        finally:
            ctrl.shutdown()
        self.assertTrue(any(st == "unavailable" for st, _ in statuses))
        self.assertFalse(any("still shutting down" in detail for _, detail in statuses))
        self.assertTrue(any("Microphone" in msg for msg in alerts))

    def test_tinyasr_replaces_whisper_and_transcribes_hinglish_offline(self) -> None:
        import types
        from unittest import mock
        import core.realtime_voice as rv_mod

        repo = Path(__file__).resolve().parent.parent
        reqs = (repo / "requirements.txt").read_text(encoding="utf-8")
        self.assertIn("pytinyasr", reqs)
        self.assertNotIn("SpeechRecognition", reqs)

        launcher_src = (repo / "bootstrap_launcher.py").read_text(encoding="utf-8")
        self.assertIn("pytinyasr", launcher_src)
        self.assertNotIn("speech_recognition", launcher_src)

        en_model = mock.MagicMock()
        en_model.transcribe.return_value = types.SimpleNamespace(text="open youtube")
        hi_model = mock.MagicMock()
        hi_model.transcribe.return_value = types.SimpleNamespace(text="time kya hua")
        lid = mock.MagicMock()
        lid.detect.return_value = types.SimpleNamespace(language="hi", probability=0.91)

        def _fake_load(lang, **_kwargs):
            return hi_model if lang == "hi" else en_model

        fake_tinyasr = types.SimpleNamespace(
            Model=types.SimpleNamespace(from_pretrained=mock.Mock(side_effect=_fake_load)),
            LanguageDetector=types.SimpleNamespace(from_pretrained=mock.Mock(return_value=lid)),
        )
        ctrl = RealtimeVoiceController(
            command_handler=lambda text: f"ok:{text}",
            config=VoiceConfig(language_mode="hinglish"),
        )
        try:
            with mock.patch.object(rv_mod, "pytinyasr", fake_tinyasr):
                ctrl._load_models()
                self.assertEqual(ctrl.get_diagnostics()["stt_backend"], "tinyasr")
                # LID picks Hindi -> routes to hi_model
                self.assertEqual(ctrl._transcribe(b"\x00\x00" * 160), "time kya hua")
                hi_model.transcribe.assert_called_once()
                # LID picks English -> routes to en_model
                lid.detect.return_value = types.SimpleNamespace(language="en", probability=0.94)
                self.assertEqual(ctrl._transcribe(b"\x00\x00" * 160), "open youtube")
                en_model.transcribe.assert_called_once()
        finally:
            ctrl.shutdown()
        en_model.close.assert_called_once()
        hi_model.close.assert_called_once()
        lid.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()


