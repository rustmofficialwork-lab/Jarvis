from __future__ import annotations

import ctypes
import json
import os
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bootstrap import ensure_default_files
from config import JarvisConfig
from core.agents import AgentStep, VerifierAgent
from core.brain import Brain
from core.desktop_automation import open_application
from core.hud import FloatingHUD
from core.llm_clients import LLMResponse, LLMRouter
from core.memory import MemoryEngine
from core.rag import LocalRAG, _chunk_text
from core.reflex import ReflexEngine
from core.realtime_voice import RealtimeVoiceController, VoiceConfig
from core.safety import is_immutable_target, validate_generated_code
from core.vision import analyze_screen
from core.voice import VoiceEngine
from skills.files_skill import organize_folder
from skills.web_skill import open_url
from core.time_machine import TimeMachine
from main import JarvisApp
from skills import system_skill, timer_skill


class TestV4Regressions(unittest.TestCase):
    def test_brain_owns_execution_and_app_keeps_compatibility_facade(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            shutil.copytree(ROOT / "skills", root / "skills")
            app = JarvisApp(base_dir=root, headless=True)
            try:
                self.assertIn("Abhi time", app.brain.handle_command("time kya hua"))
                self.assertIn("Abhi time", app.handle_command("time kya hua"))
                app.mcp_supervisor.invoke_mcp_tool = mock.Mock(
                    return_value={"ok": True, "result": {"document": "notes"}}
                )
                result = json.loads(app.handle_command(
                    '/mcp call docs::read_doc {"path":"notes.txt"} --confirm'
                ))
                self.assertTrue(result["ok"])
                app.mcp_supervisor.invoke_mcp_tool.assert_called_once_with(
                    "docs::read_doc",
                    {"path": "notes.txt"},
                    agent_name="brain",
                    confirmed=True,
                )
            finally:
                app.shutdown()

    def test_brain_routes_interactive_controls_and_snapshot_restore(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            app = JarvisApp(base_dir=Path(td), headless=True)
            try:
                app.voice_ctrl.enable_listening = mock.Mock(return_value=False)
                app.voice_ctrl.get_status = mock.Mock(return_value={
                    "enabled": False, "state": "unavailable", "detail": "No local model"
                })
                self.assertIn("No local model", app.handle_command("/voice on"))
                app.voice_ctrl.enable_listening.assert_called_once()

                app.brain.runtime.status_snapshot = lambda: {"health": "ok"}
                self.assertEqual(json.loads(app.handle_command("status")), {"health": "ok"})
                self.assertEqual(json.loads(app.handle_command("mcp status"))["enabled"], False)

                restore = mock.Mock(return_value={"ok": True, "id": "snapshot_1"})
                app.time_machine.restore = restore
                denied = json.loads(app.handle_command("/restore snapshot snapshot_1"))
                self.assertTrue(denied["confirmation_required"])
                restore.assert_not_called()
                accepted = json.loads(app.handle_command("/restore snapshot snapshot_1 --confirm"))
                self.assertTrue(accepted["ok"])
                restore.assert_called_once_with("snapshot_1")

                with mock.patch.object(app.brain, "handle_command", return_value="") as handle:
                    app.hud.on_toggle_listen()
                handle.assert_called_once_with("/voice toggle")
                with mock.patch.object(app.brain, "handle_command", return_value="") as handle:
                    app.hud.on_open_dashboard()
                handle.assert_called_once_with("open dashboard")
                self.assertTrue(app.dashboard.rollback_fn("snapshot_1")["ok"])
            finally:
                app.shutdown()

    def test_offline_screen_vision_is_not_reported_as_analysis(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            image = Path(td) / "screen.png"
            image.write_bytes(b"test image")
            response = LLMResponse(
                text="Add a configured vision provider.",
                provider="offline",
                model="local-rule-engine",
            )
            fake_llm = mock.Mock()
            fake_llm.analyze_image.return_value = response
            with mock.patch(
                "core.vision.capture_screenshot",
                return_value={"ok": True, "path": str(image)},
            ):
                result = analyze_screen(fake_llm, "Describe the screen.")
            self.assertFalse(result["ok"])
            self.assertEqual(result["analysis"], "")
            self.assertIn("no configured vision provider", result["error"].lower())
            self.assertFalse(image.exists())

    def test_browser_launch_failure_is_not_reported_as_success(self) -> None:
        with mock.patch("core.desktop_automation.webbrowser.open", return_value=False):
            app_result = open_application("https://example.com")
        with mock.patch("skills.web_skill.webbrowser.open", return_value=False):
            skill_result = open_url("https://example.com")
        self.assertFalse(app_result["ok"])
        self.assertFalse(skill_result["ok"])

    def test_folder_organization_requires_a_successful_rollback_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td) / "notes"
            folder.mkdir()
            source = folder / "note.txt"
            source.write_text("keep me", encoding="utf-8")
            time_machine = mock.Mock()
            time_machine.snapshot.return_value = None

            result = organize_folder(str(folder), context={"time_machine": time_machine})
            self.assertFalse(result["ok"])
            self.assertTrue(source.exists())
            time_machine.snapshot.assert_called_once()

            time_machine = TimeMachine(Path(td) / "snapshots")
            result = organize_folder(str(folder), context={"time_machine": time_machine})
            self.assertTrue(result["ok"])
            self.assertFalse(source.exists())
            self.assertTrue(time_machine.restore(result["snapshot_id"])["ok"])
            self.assertTrue(source.exists())

    def test_file_transcription_is_local_only_unless_online_stt_is_opted_in(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg = JarvisConfig.from_env(root, load_env=False)
            cfg.voice_stt_provider = "auto"
            cfg.voice_whisper_model = "local-whisper"
            cfg.voice_allow_online_stt = False
            audio = root / "sample.wav"
            audio.write_bytes(b"audio")
            captured = {}

            def unavailable_whisper(model_name, **kwargs):
                captured.update(model_name=model_name, **kwargs)
                raise FileNotFoundError("model is not installed")

            class FakeRecognizer:
                recognize_google = mock.Mock(return_value="recognized online")

                def record(self, _source):
                    return object()

            class FakeAudioFile:
                def __init__(self, _path):
                    pass

                def __enter__(self):
                    return self

                def __exit__(self, *_args):
                    return False

            whisper_module = types.ModuleType("faster_whisper")
            whisper_module.WhisperModel = unavailable_whisper
            recognition_module = types.ModuleType("speech_recognition")
            recognition_module.Recognizer = FakeRecognizer
            recognition_module.AudioFile = FakeAudioFile
            with mock.patch.dict(sys.modules, {
                "faster_whisper": whisper_module,
                "speech_recognition": recognition_module,
            }):
                engine = VoiceEngine(cfg)
                try:
                    self.assertEqual(engine.transcribe_file(audio), "")
                    self.assertTrue(captured["local_files_only"])
                    FakeRecognizer.recognize_google.assert_not_called()

                    cfg.voice_allow_online_stt = True
                    self.assertEqual(engine.transcribe_file(audio), "recognized online")
                    FakeRecognizer.recognize_google.assert_called_once()
                finally:
                    engine.stop_speaking()

    def test_voice_auto_start_waits_until_brain_runtime_is_attached(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            def check_runtime(controller):
                app = controller.command_handler.__self__
                self.assertIsNotNone(app.brain.runtime)
                return False

            with mock.patch.dict(os.environ, {"VOICE_AUTO_START": "true"}), mock.patch(
                "main.RealtimeVoiceController.enable_listening", autospec=True, side_effect=check_runtime
            ) as enable:
                app = JarvisApp(base_dir=Path(td), headless=True)
            try:
                enable.assert_called_once()
            finally:
                app.shutdown()

    def test_sensitive_memory_is_rejected_and_not_in_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            app = JarvisApp(base_dir=Path(td), headless=True)
            try:
                reply = app.handle_command("remember: api_key=plain-sensitive-placeholder")
                self.assertIn("can't store", reply)
                self.assertIsNone(app.memory.get_preference("api_key"))
                app.handle_command("my password is plain-sensitive-placeholder")
                self.assertFalse(any("password" in turn["content"] for turn in app.memory.recent_turns()))
                self.assertEqual(app.memory.stats()["episodic_items"], 0)
                app.handle_command("rm -rf / password=plain-sensitive-placeholder")
                audit = (Path(td) / "logs" / "safety_audit.jsonl").read_text(encoding="utf-8")
                self.assertNotIn("plain-sensitive-placeholder", audit)
                with self.assertRaises(ValueError):
                    app.memory.set_preference("token", "plain-sensitive-placeholder")
                conn = app.memory._connect()
                try:
                    conn.execute(
                        "INSERT INTO long_term (key, value, category, updated_at) VALUES (?, ?, ?, ?)",
                        ("access_token", "legacy-sensitive-value", "preference", 1),
                    )
                    conn.commit()
                finally:
                    conn.close()
                app.memory.set_preference("editor", "VSCode")
                app.memory.add_turn("user", "I am working on Project Atlas")
                prompt = app.brain.build_system_prompt(
                    "casual_witty",
                    conversation_context="user: I am working on Project Atlas",
                )
                self.assertNotIn("legacy-sensitive-value", prompt)
                self.assertIn("editor=VSCode", prompt)
                self.assertIn("Project Atlas", prompt)
            finally:
                app.shutdown()

    def test_self_test_does_not_write_test_memory_and_reports_check_status(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            shutil.copytree(ROOT / "skills", root / "skills")
            app = JarvisApp(base_dir=root, headless=True)
            try:
                before = app.memory.stats()["long_term_items"]
                result = app.run_self_test()
                self.assertTrue(result["ok"])
                self.assertEqual(app.memory.stats()["long_term_items"], before)
                self.assertNotIn("test_mode", app.memory.all_preferences())
            finally:
                app.shutdown()

    def test_voice_model_loading_never_downloads_models(self) -> None:
        controller = RealtimeVoiceController(
            command_handler=lambda _text: "ok",
            config=VoiceConfig(enabled=False, stt_provider="faster_whisper"),
        )
        class FakeWhisper:
            def __init__(self, *_args, **kwargs):
                self.local_files_only = kwargs.get("local_files_only")

        try:
            with mock.patch("core.realtime_voice.WhisperModel", FakeWhisper):
                controller._load_models()
            self.assertEqual(controller._whisper.local_files_only, True)
            self.assertEqual(controller.get_diagnostics()["stt_backend"], "faster_whisper")
        finally:
            controller.shutdown()

    def test_volume_control_uses_verified_windows_readback(self) -> None:
        if system_skill.os.name != "nt":
            unsupported = system_skill.set_volume(40)
            self.assertFalse(unsupported["ok"])
            self.assertIn("not implemented", unsupported["error"])
            return
        class FakeWinMM:
            value = 0

            def waveOutSetVolume(self, _device, value):
                self.value = value
                return 0

            def waveOutGetVolume(self, _device, output):
                ctypes.cast(output, ctypes.POINTER(ctypes.c_uint)).contents.value = self.value
                return 0

        fake_winmm = FakeWinMM()
        with mock.patch("skills.system_skill.os.name", "nt"), mock.patch(
            "skills.system_skill.ctypes.WinDLL", return_value=fake_winmm, create=True
        ):
            result = system_skill.set_volume(40)
        self.assertTrue(result["ok"])
        self.assertIn("40%", result["output"])

    def test_lock_pc_checks_windows_command_exit_code(self) -> None:
        with mock.patch("skills.system_skill.os.name", "nt"):
            with mock.patch("skills.system_skill.subprocess.run") as run:
                run.return_value.returncode = 1
                result = system_skill.lock_pc()
        self.assertFalse(result["ok"])
        self.assertIn("exit code 1", result["error"])

    def test_safety_alias_and_immutable_checks(self) -> None:
        self.assertFalse(validate_generated_code("import os as o\no.system('ls')\n").allowed)
        self.assertFalse(validate_generated_code("from shutil import rmtree as rm\nrm('x')\n").allowed)
        self.assertFalse(validate_generated_code("import importlib\nimportlib.import_module('os')\n").allowed)
        self.assertTrue(is_immutable_target("./core/safety.py", ROOT))
        self.assertTrue(is_immutable_target(r"core\supervisor.py", ROOT))

    def test_bootstrap_repairs_wrong_json_type(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            ensure_default_files(tmp)
            err_log = tmp / "data" / "error_log.json"
            err_log.write_text('{"wrong": "dict"}', encoding="utf-8")
            repaired = ensure_default_files(tmp)
            self.assertTrue(any("repaired" in r for r in repaired))
            self.assertEqual(json.loads(err_log.read_text(encoding="utf-8")), [])

    def test_rag_no_duplicate_trailing_chunk_and_auto_reindex(self) -> None:
        chunks = _chunk_text("a" * 900, chunk_size=700, overlap=120)
        self.assertEqual(len(chunks), 2)
        with tempfile.TemporaryDirectory() as td:
            kb = Path(td)
            rag = LocalRAG(kb)
            (kb / "one.md").write_text("kubernetes pod deployment notes", encoding="utf-8")
            hits = rag.search("kubernetes")
            self.assertTrue(hits)
            self.assertEqual(hits[0]["source"], "one.md")

    def test_brain_word_boundaries_and_llm_greeting(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = JarvisConfig.from_env(tmp, load_env=False)
            mem = MemoryEngine(tmp / "data" / "mem.db")
            brain = Brain(cfg, mem, ReflexEngine())
            self.assertEqual(brain.select_tone("tell me about breakfast"), "casual_witty")
            self.assertEqual(brain.route("tell me about barcode").tier, "fast")
            self.assertNotIn("Offline Reflex mode", LLMRouter._offline_response("which machine is better"))

    def test_reflex_multi_step_defers_to_swarm(self) -> None:
        rx = ReflexEngine()
        self.assertIsNone(rx.match("open chrome and then search python"))
        self.assertEqual(rx.match("what time is it").action, "get_time")

    def test_verifier_empty_output_fails(self) -> None:
        step = AgentStep(id=1, description="test")
        self.assertFalse(VerifierAgent.verify(step, {"ok": True, "output": ""}))
        self.assertTrue(VerifierAgent.verify(step, {"ok": True, "output": "done"}))

    def test_hud_headless_no_queue_leak(self) -> None:
        hud = FloatingHUD(enabled=False)
        hud.set_state("THINKING")
        self.assertTrue(hud._queue.empty())
        hud.update_voice_status("unavailable", "Microphone permission denied.")
        self.assertEqual(hud.state, "ERROR")

    def test_timer_and_volume_invalid_inputs(self) -> None:
        self.assertFalse(timer_skill.set_timer("bad")["ok"])
        self.assertFalse(system_skill.set_volume("bad")["ok"])

    def test_main_remember_empty_and_unique_notes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            app = JarvisApp(base_dir=Path(td), headless=True)
            try:
                self.assertIn("Example", app.handle_command("remember:   "))
                app.handle_command("remember: first note")
                app.handle_command("remember: second note")
                notes = [v for k, v in app.memory.all_preferences().items() if k.startswith("note_")]
                self.assertEqual(len(notes), 2)
            finally:
                app.shutdown()

    def test_time_machine_ignores_nested_snapshots_dir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "a.txt").write_text("hello", encoding="utf-8")
            tm = TimeMachine(root / "snapshots")
            sid = tm.snapshot([root], label="full_root")
            self.assertIsNotNone(sid)
            snap_dir = root / "snapshots" / sid
            self.assertFalse(any(p.name == "snapshots" for p in snap_dir.rglob("*")))


if __name__ == "__main__":
    unittest.main()
