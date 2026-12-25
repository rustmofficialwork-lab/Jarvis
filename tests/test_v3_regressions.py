from __future__ import annotations

import io
import json
import queue
import sys
import tempfile
import types
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config import JarvisConfig
from core.agents import AgentStep, MultiAgentSwarm
from core.dashboard import StatusDashboard
from core.desktop_automation import open_application
from core.device_bridge import DeviceBridgeServer
from core.llm_clients import LLMRouter, _extract_openai_response_text
from core.mcp_bridge import MCPBridge
from core.supervisor import MCPToolSupervisor
from core.reflex import ReflexEngine
from core.self_healing import SelfHealingEngine
from core.skills_loader import SkillsLoader
from core.supervisor import _extract_missing_module
from core.time_machine import TimeMachine
from core.voice import VoiceEngine
from core.realtime_voice import RealtimeVoiceController, VoiceConfig
from core.voice import RealtimeVoiceController as PublicRealtimeVoiceController
from main import JarvisApp
from skills import files_skill, web_skill


class TestV3Regressions(unittest.TestCase):
    def test_reflex_priority_and_boundaries(self) -> None:
        rx = ReflexEngine()

        # Timer beats generic "start <app>"
        t = rx.match("start timer for 5 min")
        self.assertIsNotNone(t)
        self.assertEqual((t.skill, t.action, t.params["seconds"]), ("timer_skill", "set_timer", 300))

        # Hinglish timer
        th = rx.match("5 min ka timer lagao")
        self.assertIsNotNone(th)
        self.assertEqual((th.skill, th.action, th.params["seconds"]), ("timer_skill", "set_timer", 300))

        # Hinglish RAG
        kb = rx.match("mere notes me se docker commands batao")
        self.assertIsNotNone(kb)
        self.assertEqual((kb.skill, kb.action, kb.params["query"]), ("rag_skill", "search", "docker commands"))

        # False positives eliminated
        self.assertIsNone(rx.match("create a happy birthday note"))
        self.assertIsNone(rx.match("commute time"))
        self.assertIsNone(rx.match("permute list"))
        self.assertIsNone(rx.match("unmute"))
        self.assertIsNone(rx.match("today I went to the market"))
        self.assertIsNone(rx.match("sort array elements"))

        # Valid time / date still work
        self.assertEqual(rx.match("time kya hua").action, "get_time")
        self.assertEqual(rx.match("aaj ki tarikh").action, "get_date")
        self.assertEqual(rx.match("mute").params["level"], 0)

    def test_files_skill_resolves_known_folders(self) -> None:
        p = files_skill._resolve_folder_path("downloads")
        self.assertEqual(p.name.lower(), "downloads")
        with tempfile.TemporaryDirectory() as td:
            actual = Path(td)
            self.assertEqual(files_skill._resolve_folder_path(str(actual)), actual.resolve())

    def test_web_skill_blocks_bad_schemes(self) -> None:
        self.assertFalse(web_skill.open_url("javascript:alert(1)")["ok"])
        self.assertFalse(web_skill.open_url("file:///etc/passwd")["ok"])

    def test_openai_response_extractor_and_vision_fallback(self) -> None:
        nested = {
            "output": [
                {"content": [{"type": "output_text", "text": "Part 1 "}, {"type": "output_text", "text": "Part 2"}]}
            ]
        }
        self.assertEqual(_extract_openai_response_text(nested), "Part 1 Part 2")
        self.assertEqual(_extract_openai_response_text({"output_text": "Direct"}), "Direct")

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            img = root / "shot.png"
            img.write_bytes(b"fake-png-bytes")
            cfg = JarvisConfig.from_env(root)
            cfg.gemini_api_key = ""
            cfg.openai_api_key = "sk-test"
            router = LLMRouter(cfg)
            with mock.patch("core.llm_clients._http_json", return_value=nested):
                resp = router.analyze_image(img, "describe this")
            self.assertEqual(resp.provider, "openai")
            self.assertEqual(resp.text, "Part 1 Part 2")

    def test_swarm_passes_context_to_skills(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            skills_dir = root / "skills"
            skills_dir.mkdir()
            (skills_dir / "ctx_skill.py").write_text(
                "def ping(context=None):\n"
                "    return {'ok': True, 'output': context.get('marker', 'missing') if context else 'none'}\n",
                encoding="utf-8",
            )
            cfg = JarvisConfig.from_env(root)
            skills = SkillsLoader(root, skills_dir, root / "drafts", root / "logs")
            skills.load_all()
            swarm = MultiAgentSwarm(LLMRouter(cfg), skills)
            with mock.patch.object(
                swarm.planner,
                "plan",
                return_value=[AgentStep(id=1, description="ping", skill="ctx_skill", action="ping", params={})],
            ):
                res = swarm.run("run ping", context={"marker": "ctx-ok"})
            self.assertTrue(res["ok"])
            self.assertIn("ctx-ok", res["output"])

    def test_skills_loader_marks_real_exceptions(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            skills_dir = root / "skills"
            skills_dir.mkdir()
            (skills_dir / "boom_skill.py").write_text(
                "def fail():\n    return 1 / 0\n",
                encoding="utf-8",
            )
            loader = SkillsLoader(root, skills_dir, root / "drafts", root / "logs")
            loader.load_all()
            res = loader.execute("boom_skill", "fail")
            self.assertFalse(res["ok"])
            self.assertTrue(res.get("exception"))
            self.assertIn("ZeroDivisionError", str(res.get("traceback", "")))

    def test_device_bridge_traversal_content_length_and_token_persist(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            inbox = Path(td) / "inbox"
            bridge = DeviceBridgeServer("127.0.0.1", 0, inbox, lambda c: f"ok:{c}", token="")
            self.assertTrue(bridge.token)
            self.assertIsNotNone(bridge.token_path)
            self.assertTrue(bridge.token_path.exists())
            tok = bridge.token
            self.assertTrue(bridge.start())
            try:
                # Traversal attempts must be rejected (400)
                for bad_name in ("..", ".", "../evil.txt", "..\\evil.txt", "dir/", "C:evil.txt", ""):
                    req = urllib.request.Request(
                        f"{bridge.url}/transfer",
                        data=json.dumps({"filename": bad_name, "content": "x"}).encode("utf-8"),
                        headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
                        method="POST",
                    )
                    with self.assertRaises(urllib.error.HTTPError) as ctx:
                        urllib.request.urlopen(req, timeout=3)
                    self.assertEqual(ctx.exception.code, 400, f"failed for {bad_name!r}")

                # Invalid Content-Length returns 400 instead of crashing handler
                req_cl = urllib.request.Request(
                    f"{bridge.url}/transfer",
                    data=b"{}",
                    headers={"Authorization": f"Bearer {tok}", "Content-Length": "invalid-cl"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx_cl:
                    urllib.request.urlopen(req_cl, timeout=3)
                self.assertEqual(ctx_cl.exception.code, 400)

                # Valid transfer with query string succeeds
                req_ok = urllib.request.Request(
                    f"{bridge.url}/transfer?v=1",
                    data=json.dumps({"filename": "hello.txt", "content": "namaste"}).encode("utf-8"),
                    headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req_ok, timeout=3) as resp:
                    self.assertEqual(resp.status, 200)
                self.assertEqual((inbox / "hello.txt").read_text(encoding="utf-8"), "namaste")
            finally:
                bridge.stop()

    def test_dashboard_query_string_and_invalid_content_length(self) -> None:
        dash = StatusDashboard("127.0.0.1", 0, lambda: {"ok": True}, lambda _sid: True)
        self.assertTrue(dash.start(open_browser=False))
        try:
            self.assertNotIn(":0", dash.url)
            with urllib.request.urlopen(f"{dash.url}/api/status?t=123", timeout=3) as resp:
                self.assertEqual(resp.status, 200)
            req = urllib.request.Request(
                f"{dash.url}/api/rollback",
                data=b"{}",
                headers={"X-CSRF-Token": dash.csrf_token, "Content-Length": "not-a-number"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=3)
            self.assertEqual(ctx.exception.code, 400)
        finally:
            dash.stop()

    def test_mcp_bridge_enforces_global_and_agent_allowlists(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg_path = Path(td) / "mcp_servers.json"
            cfg_path.write_text(json.dumps({
                "enabled": True,
                "global_denied_tools": ["execute_shell"],
                "servers": {
                    "docs": {
                        "enabled": True,
                        "transport": "stdio",
                        "command": sys.executable,
                        "args": [],
                        "allowed_tools": ["read_doc", "execute_shell", "get_file_info"],
                        "require_confirmation_tools": ["read_doc"],
                        "agent_permissions": {
                            "brain": ["read_doc"],
                            "default": ["read_doc"]
                        }
                    }
                }
            }), encoding="utf-8")
            bridge = MCPBridge(cfg_path, enabled=True)
            self.assertTrue(bridge._authorized("docs", "read_doc", "brain")[0])
            self.assertFalse(bridge._authorized("docs", "execute_shell", "brain")[0])
            self.assertFalse(bridge._authorized("docs", "get_file_info", "unknown_agent")[0])
            callback_calls = []
            prompting_bridge = MCPBridge(
                cfg_path,
                enabled=True,
                confirmation_callback=lambda server, tool, args: callback_calls.append((server, tool, args)) or False,
            )
            confirmation = prompting_bridge.call_tool("docs::read_doc", {"path": "notes.txt"}, agent_name="brain")
            self.assertTrue(confirmation["confirmation_required"])
            self.assertEqual(callback_calls, [("docs", "read_doc", {"path": "notes.txt"})])
            retry_bridge = MCPBridge(cfg_path, enabled=True)
            attempts = []
            def flaky_discovery(coro):
                coro.close()
                attempts.append(1)
                if len(attempts) == 1:
                    raise RuntimeError("temporary discovery failure")
                return []
            retry_bridge._run = flaky_discovery
            self.assertEqual(retry_bridge._list_tools_with_retry("docs"), [])
            self.assertEqual(len(attempts), 2)
            bad_args = bridge.call_tool("docs::read_doc", ["not", "an", "object"])
            self.assertFalse(bad_args["ok"])
            self.assertIn("JSON object", bad_args["error"])
            self.assertFalse(MCPBridge(cfg_path, enabled=False).list_enabled_servers())

    def test_mcp_browser_oauth_uses_encrypted_persistent_store(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bridge = MCPBridge(root / "data" / "mcp_servers.json", enabled=True)
            created = {}

            class FakeFileOAuthStore:
                def __init__(self, path, encryption_key=None):
                    created["path"] = Path(path)
                    created["key"] = encryption_key

            class FakeBrowserAuth:
                def __init__(self, app_name, store=None):
                    created["app_name"] = app_name
                    created["store"] = store

            mcp_module = types.ModuleType("mcp")
            mcp_module.__path__ = []
            client_module = types.ModuleType("mcp.client")
            client_module.__path__ = []
            oauth_module = types.ModuleType("mcp.client.oauth")
            oauth_module.FileOAuthStore = FakeFileOAuthStore
            oauth_module.BrowserAuth = FakeBrowserAuth
            modules = {
                "mcp": mcp_module,
                "mcp.client": client_module,
                "mcp.client.oauth": oauth_module,
            }
            key = "a" * 64
            with mock.patch.dict(sys.modules, modules), mock.patch.dict(
                "os.environ", {"MCP_OAUTH_STORE_KEY": key}
            ):
                auth = bridge._build_oauth_auth(
                    "remote_server",
                    "https://mcp.example.com/mcp",
                    {"allow_insecure_http": False},
                    {"type": "oauth_browser", "app_name": "JARVIS"},
                )
                auth_again = bridge._build_oauth_auth(
                    "remote_server",
                    "https://mcp.example.com/mcp",
                    {"allow_insecure_http": False},
                    {"type": "oauth_browser", "app_name": "JARVIS"},
                )
                self.assertIs(auth_again, auth)
                self.assertIsInstance(auth, FakeBrowserAuth)
                self.assertEqual(created["app_name"], "JARVIS")
                self.assertEqual(created["key"], key)
                self.assertTrue(
                    created["path"].is_relative_to(root / "data" / "mcp_oauth_tokens")
                )
                with mock.patch.dict("os.environ", {"MCP_OAUTH_STORE_KEY": "not-a-key"}):
                    with self.assertRaisesRegex(ValueError, "64-character"):
                        bridge._build_oauth_auth(
                            "remote_server", "https://mcp.example.com/mcp", {},
                            {"type": "oauth_browser"},
                        )

    def test_voice_doctor_reports_readiness_without_opening_microphone(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            controller = RealtimeVoiceController(
                command_handler=lambda _text: "ok",
                config=VoiceConfig(
                    enabled=False,
                    vosk_hi_path=str(root / "missing-hi-model"),
                    vosk_en_path=str(root / "missing-en-model"),
                ),
            )
            try:
                report = controller.get_diagnostics()
                self.assertFalse(report["enabled"])
                self.assertFalse(report["microphone_open"])
                self.assertFalse(report["models_loaded"])
                self.assertFalse(report["model_directories"]["vosk_hindi"]["exists"])
                self.assertFalse(report["model_directories"]["vosk_english"]["exists"])
                self.assertIn("sounddevice", report["dependencies"])
            finally:
                controller.shutdown()

    def test_mcp_supervisor_routes_qualified_tools_and_status(self) -> None:
        class FakeBridge:
            enabled = True

            def get_agent_tool_schemas(self, agent_name="default"):
                return [{"qualified_name": "docs::read_doc", "agent": agent_name}]

            def call_tool(self, qualified_name, arguments=None, agent_name="default", confirmed=False):
                return {"ok": True, "qualified_name": qualified_name, "arguments": arguments,
                        "agent": agent_name, "confirmed": confirmed}

            def get_status(self):
                return {"enabled": True, "servers": {"docs": {"state": "connected"}}}

        supervisor = MCPToolSupervisor(FakeBridge())
        self.assertEqual(supervisor.list_mcp_tools("brain")[0]["qualified_name"], "docs::read_doc")
        result = supervisor.invoke_mcp_tool("docs::read_doc", {"path": "notes.txt"}, "brain", True)
        self.assertTrue(result["ok"])
        self.assertEqual(result["qualified_name"], "docs::read_doc")
        self.assertTrue(result["confirmed"])
        self.assertEqual(supervisor.get_mcp_status()["servers"]["docs"]["state"], "connected")

    def test_mcp_bridge_passes_env_dict(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            srv = root / "echo_env_mcp.py"
            srv.write_text(
                "import json, os, sys\n"
                "for line in sys.stdin:\n"
                "    msg = json.loads(line)\n"
                "    if msg.get('method') == 'tools/call':\n"
                "        print(json.dumps({'jsonrpc':'2.0','id':msg['id'],'result':{'secret_val':os.environ.get('MY_MCP_TEST_ENV','')}}), flush=True)\n"
                "        break\n",
                encoding="utf-8",
            )
            cfg_path = root / "mcp_servers.json"
            cfg_path.write_text(
                json.dumps({
                    "servers": {
                        "env_echo": {
                            "enabled": True,
                            "command": sys.executable,
                            "args": [str(srv)],
                            "env": {"MY_MCP_TEST_ENV": "jarvis-env-ok"},
                            "allowed_tools": ["ping"],
                        }
                    }
                }),
                encoding="utf-8",
            )
            bridge = MCPBridge(cfg_path)
            res = bridge.call_stdio_tool("env_echo", "ping", {})
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["result"]["secret_val"], "jarvis-env-ok")

    def test_self_healing_sends_retry_feedback_and_atomic_write(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            target = root / "calc.py"
            target.write_text("def add(a, b): return a - b\n", encoding="utf-8")
            tm = TimeMachine(root / "snapshots")
            cfg = JarvisConfig.from_env(root)
            healer = SelfHealingEngine(root, root / "data", root / "sandbox", root / "logs", tm, LLMRouter(cfg), max_attempts=2)

            seen_errors: list[str] = []

            def fake_patch(_orig: str, err: str) -> str:
                seen_errors.append(err)
                if len(seen_errors) == 1:
                    return "def add(a, b):\n    return (\n"  # syntax error
                return "def add(a, b):\n    return a + b\n"

            res = healer.attempt_heal(target, "wrong output", patch_generator=fake_patch)
            self.assertTrue(res["ok"], res)
            self.assertEqual(len(seen_errors), 2)
            self.assertIn("Previous attempt failed:", seen_errors[1])
            self.assertIn("SyntaxError", seen_errors[1])
            self.assertIn("a + b", target.read_text(encoding="utf-8"))

    def test_realtime_voice_is_exposed_from_core_voice(self) -> None:
        self.assertIs(PublicRealtimeVoiceController, RealtimeVoiceController)

    def test_realtime_voice_does_not_load_models_before_opt_in(self) -> None:
        controller = RealtimeVoiceController(
            command_handler=lambda _text: "ok",
            config=VoiceConfig(enabled=False),
        )
        try:
            self.assertFalse(controller.get_status()["enabled"])
            self.assertFalse(controller._models_loaded)
        finally:
            controller.shutdown()

    def test_windowless_voice_autostart_keeps_runtime_alive(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            app = JarvisApp(base_dir=Path(td), headless=True)
            app.voice_ctrl.get_status = lambda: {"enabled": True}
            def stop_loop(_seconds):
                app._running = False
            with mock.patch.object(sys, "stdin", None), mock.patch.object(sys, "stdout", None), mock.patch(
                "main.time.sleep", side_effect=stop_loop
            ):
                self.assertEqual(app.run_interactive(), 0)

    def test_voice_command_queue_drops_stale_work_after_disable(self) -> None:
        executed: list[str] = []
        controller = RealtimeVoiceController(
            command_handler=lambda command: executed.append(command) or "ok",
            config=VoiceConfig(enabled=False),
        )
        try:
            controller._enabled.set()
            controller._stop.clear()
            def dequeue_then_disable(block=True, timeout=None):
                if not block:
                    raise queue.Empty
                controller._enabled.clear()
                controller._stop.set()
                return "open settings"
            controller._commands.get = dequeue_then_disable
            controller._command_loop()
            self.assertEqual(executed, [])
        finally:
            controller.shutdown()

    def test_voice_none_stdout_and_no_player_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = JarvisConfig.from_env(Path(td))
            cfg.voice_enabled = True
            voice = VoiceEngine(cfg)
            with mock.patch.object(sys, "stdout", None):
                voice.speak("hello windowless", blocking=True)
            with mock.patch("core.voice._find_audio_player_cmd", return_value=None):
                fake_edge = mock.MagicMock()
                with mock.patch.dict(sys.modules, {"edge_tts": fake_edge}):
                    self.assertFalse(voice._try_edge_tts("hello"))

    def test_supervisor_extract_missing_module(self) -> None:
        self.assertEqual(_extract_missing_module("ModuleNotFoundError: No module named 'PIL.Image'"), "Pillow")
        self.assertEqual(_extract_missing_module("ModuleNotFoundError: No module named 'cv2'"), "opencv-python")
        self.assertEqual(_extract_missing_module("ModuleNotFoundError: No module named 'bs4'"), "beautifulsoup4")
        self.assertIsNone(_extract_missing_module("ModuleNotFoundError: No module named 'bad;rm -rf'"))
        self.assertIsNone(_extract_missing_module("Some other error"))

    def test_main_pythonw_none_stdin_stdout_safe_and_hud_state_order(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            app = JarvisApp(base_dir=Path(td), headless=True)
            # 1. Windowless pythonw mode (stdin=None, stdout=None) exits cleanly with zero crash
            with mock.patch.object(sys, "stdin", None), mock.patch.object(sys, "stdout", None):
                rc = app.run_interactive()
            self.assertEqual(rc, 0)

            # 2. Interactive HUD state transition sets SPEAKING around voice.speak and ends IDLE
            app2 = JarvisApp(base_dir=Path(td), headless=True)
            states: list[str] = []
            orig_set = app2.hud.set_state
            app2.hud.set_state = lambda s: (states.append(s), orig_set(s))
            with mock.patch("builtins.input", side_effect=["time kya hua", "exit"]), mock.patch.object(
                app2.voice, "speak", side_effect=lambda _t, blocking=True: states.append(f"VOICE:{app2.hud.state}")
            ):
                rc2 = app2.run_interactive()
            self.assertEqual(rc2, 0)
            self.assertIn("VOICE:SPEAKING", states)
            self.assertEqual(states[-1], "IDLE")

    def test_desktop_automation_windows_console_flags(self) -> None:
        with mock.patch("core.desktop_automation.os.name", "nt"), mock.patch(
            "core.desktop_automation.shutil.which", return_value="C:\\Windows\\System32\\cmd.exe"
        ), mock.patch("core.desktop_automation.subprocess.Popen") as popen_mock:
            res = open_application("cmd")
        self.assertTrue(res["ok"])
        _, kwargs = popen_mock.call_args
        self.assertEqual(kwargs.get("creationflags"), 0x00000010)  # CREATE_NEW_CONSOLE, NOT CREATE_NO_WINDOW


if __name__ == "__main__":
    unittest.main()
