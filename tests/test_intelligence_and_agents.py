from __future__ import annotations

import json
import sys
import tempfile
import unittest
from unittest import mock
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config import JarvisConfig
from core.agents import MultiAgentSwarm
from core.background_worker import BackgroundWorker
from core.brain import Brain
from core.builder import AutonomousBuilder
from core.cache import PromptCache
from core.dashboard import StatusDashboard
from core.device_bridge import DeviceBridgeServer
from core.llm_clients import LLMRouter
from core.settings_ui import check_provider_connection
from core.mcp_bridge import MCPBridge
from core.memory import MemoryEngine
from core.proactive import ProactiveMonitor
from core.reflex import ReflexEngine
from core.self_healing import SelfHealingEngine
from core.skills_loader import SkillsLoader
from core.time_machine import TimeMachine
from core.voice import VoiceBiometrics, VoiceEngine


class TestReflexBrainLLM(unittest.TestCase):
    def test_multilingual_reflex_matching(self):
        rx = ReflexEngine()
        self.assertEqual(rx.match("time kya hua").action, "get_time")
        self.assertEqual(rx.match("chrome kholo").params["app"], "chrome")
        self.assertEqual(rx.match("volume 40%").params["level"], 40)
        self.assertEqual(rx.match("timer for 2 min").params["seconds"], 120)
        self.assertEqual(rx.match("dashboard kholo").action, "open_dashboard")
        self.assertEqual(rx.match("undo last action").action, "undo_last")
        self.assertEqual(rx.match("ek 3d game banao").action, "build_project")

    def test_brain_routing_and_tone(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = JarvisConfig.from_env(tmp, load_env=False)
            mem = MemoryEngine(tmp / "data" / "mem.db")
            brain = Brain(cfg, mem, ReflexEngine())
            self.assertEqual(brain.route("time batao").route, "reflex")
            self.assertEqual(brain.route("research X and then summarize Y").route, "swarm")
            self.assertEqual(brain.select_tone("urgent error fix"), "crisp")
            self.assertEqual(brain.select_tone("draft formal email"), "professional")

    def test_brain_exposes_mcp_status(self):
        class FakeMCP:
            def get_status(self):
                return {"enabled": True, "servers": {"docs": {"state": "connected"}}}

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = JarvisConfig.from_env(tmp, load_env=False)
            brain = Brain(cfg, MemoryEngine(tmp / "data" / "mem.db"), ReflexEngine(), mcp_bridge=FakeMCP())
            self.assertEqual(brain.get_mcp_status()["servers"]["docs"]["state"], "connected")

    def test_llm_offline_fallback_and_cache(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = JarvisConfig.from_env(tmp, load_env=False)
            cfg.gemini_api_key = ""
            cfg.groq_api_key = ""
            cfg.openai_api_key = ""
            cfg.provider_order = ["offline"]
            router = LLMRouter(cfg, cache=PromptCache(tmp / "data" / "cache.db"))
            resp = router.generate("hello jarvis")
            self.assertEqual(resp.provider, "offline")
            self.assertIn("Offline", resp.text)

    def test_cloud_router_fails_over_after_provider_timeout(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = JarvisConfig.from_env(Path(td), load_env=False)
            cfg.cerebras_api_key = "test-cerebras-key"
            cfg.groq_api_key = "test-groq-key"
            cfg.provider_order = ["cerebras", "groq", "offline"]
            router = LLMRouter(cfg)
            with mock.patch.object(
                router,
                "_call_with_retry",
                side_effect=[TimeoutError("provider timed out"), ("backup response", "groq-test-model")],
            ) as call:
                response = router.generate("test prompt", use_cache=False)
            self.assertEqual(response.provider, "groq")
            self.assertEqual(response.text, "backup response")
            self.assertEqual([c.args[0] for c in call.call_args_list], ["cerebras", "groq"])
            self.assertEqual(call.call_args_list[0].kwargs["timeout"], 8)
            self.assertEqual(call.call_args_list[1].kwargs["timeout"], 8)

    def test_cloud_provider_requests_have_short_timeouts(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = JarvisConfig.from_env(Path(td), load_env=False)
            cfg.groq_api_key = "test-groq-key"
            router = LLMRouter(cfg)
            payload = {"choices": [{"message": {"content": "ok"}}]}
            with mock.patch("core.llm_clients._http_json", return_value=payload) as request:
                text, model = router._call_groq("hello", "", "fast", 0.2, 20)
            self.assertEqual(text, "ok")
            self.assertEqual(request.call_args.kwargs["timeout"], 8)
            with mock.patch("core.llm_clients._http_json", return_value=payload) as request:
                router._call_groq("hello", "", "fast", 0.2, 20, timeout=3)
            self.assertEqual(request.call_args.kwargs["timeout"], 3)

            cfg.cerebras_api_key = "test-cerebras-key"
            with mock.patch("core.llm_clients._http_json", return_value=payload) as request:
                text, model = router._call_openai_compatible("cerebras", "hello", "", 0.2, 20)
            self.assertEqual(text, "ok")
            self.assertEqual(request.call_args.kwargs["timeout"], 8)


class TestProviderApiSmokeCheck(unittest.TestCase):
    class FakeResponse:
        status = 200

        def __init__(self, payload):
            self.payload = json.dumps(payload).encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return self.payload

    def test_groq_test_uses_chat_endpoint_and_selected_model(self):
        payload = {"choices": [{"message": {"content": "OK"}}]}
        with mock.patch(
            "core.settings_ui.urllib.request.urlopen",
            return_value=self.FakeResponse(payload),
        ) as urlopen:
            ok, detail = check_provider_connection(
                "Groq", "test-key", model="llama-3.1-8b-instant"
            )
        self.assertTrue(ok, detail)
        self.assertIn("llama-3.1-8b-instant", detail)
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.groq.com/openai/v1/chat/completions")
        self.assertEqual(json.loads(request.data)["model"], "llama-3.1-8b-instant")

    def test_gemini_test_uses_generate_content_endpoint(self):
        payload = {"candidates": [{"content": {"parts": [{"text": "OK"}]}}]}
        with mock.patch(
            "core.settings_ui.urllib.request.urlopen",
            return_value=self.FakeResponse(payload),
        ) as urlopen:
            ok, detail = check_provider_connection(
                "Gemini", "test-key", model="gemini-4-hydrogen"
            )
        self.assertTrue(ok, detail)
        request = urlopen.call_args.args[0]
        self.assertEqual(
            request.full_url,
            "https://generativelanguage.googleapis.com/v1/models/gemini-4-hydrogen:generateContent",
        )
        self.assertNotIn("Authorization", request.headers)
        self.assertIn("X-goog-api-key", request.headers)

    def test_provider_test_rejects_missing_model(self):
        ok, detail = check_provider_connection("Groq", "test-key")
        self.assertFalse(ok)
        self.assertEqual(detail, "No model selected")

    def test_legacy_groq_model_override_is_migrated(self):
        with tempfile.TemporaryDirectory() as td, mock.patch.dict(
            "os.environ", {"GROQ_FAST_MODEL": "openai/gpt-oss-20b"}
        ):
            config = JarvisConfig.from_env(Path(td), load_env=False)
        self.assertEqual(config.groq_fast_model, "llama-3.1-8b-instant")


class TestSkillsAndSelfHealing(unittest.TestCase):
    def test_skill_synthesis_and_safety_block(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            loader = SkillsLoader(tmp, tmp / "skills", tmp / "skills" / "drafts", tmp / "logs")
            ok_bad, msg_bad = loader.synthesize_and_promote(
                "evil",
                "import os\ndef boom():\n    os.system('whoami')\n",
                "import unittest\nclass T(unittest.TestCase):\n    def test_a(self): self.assertTrue(True)\n",
            )
            self.assertFalse(ok_bad)
            self.assertIn("Safety", msg_bad)

            good_code = (
                "SKILL_DESCRIPTION = 'Math helper'\n"
                "SKILL_ACTIONS = ['square']\n"
                "def square(n):\n    return {'ok': True, 'output': str(n * n)}\n"
            )
            good_test = (
                "import unittest\nfrom math_helper_skill import square\n"
                "class T(unittest.TestCase):\n"
                "    def test_sq(self): self.assertEqual(square(4)['output'], '16')\n"
            )
            ok_good, name = loader.synthesize_and_promote("math_helper", good_code, good_test)
            self.assertTrue(ok_good, msg=name)
            original = (tmp / "skills" / f"{name}.py").read_text(encoding="utf-8")
            overwrite_ok, overwrite_msg = loader.synthesize_and_promote(
                "math_helper", "def square(n): return -1\\n", good_test
            )
            self.assertFalse(overwrite_ok)
            self.assertIn("not overwritten", overwrite_msg)
            self.assertEqual((tmp / "skills" / f"{name}.py").read_text(encoding="utf-8"), original)
            exec_res = loader.execute(name, "square", {"n": 5})
            self.assertEqual(exec_res["output"], "25")

    def test_self_healing_patches_and_blocks_immutable(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            (tmp / "core").mkdir()
            (tmp / "skills").mkdir()
            immutable = tmp / "core" / "safety.py"
            immutable.write_text("# immutable\n", encoding="utf-8")
            broken = tmp / "skills" / "broken_mod.py"
            broken.write_text("def val():\n    return 1 / 0\n", encoding="utf-8")

            cfg = JarvisConfig.from_env(tmp, load_env=False)
            llm = LLMRouter(cfg)
            tm = TimeMachine(tmp / "snapshots")
            healer = SelfHealingEngine(tmp, tmp / "data", tmp / "sandbox", tmp / "logs", tm, llm)

            blk = healer.attempt_heal(immutable, "err", patch_generator=lambda c, e: "x=1\n")
            self.assertFalse(blk["ok"])

            res = healer.attempt_heal(
                broken,
                "ZeroDivisionError",
                command="val",
                test_command=[sys.executable, "-c", "import sys; sys.path.insert(0, 'skills'); import broken_mod; assert broken_mod.val() == 42"],
                patch_generator=lambda c, e: "def val():\n    return 42\n",
            )
            self.assertTrue(res["ok"], msg=res)
            self.assertIn("42", broken.read_text(encoding="utf-8"))


class TestSwarmBuilderServersAndVoice(unittest.TestCase):
    def test_builder_offline_templates(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = JarvisConfig.from_env(tmp, load_env=False)
            cfg.provider_order = ["offline"]
            cfg.gemini_api_key = cfg.groq_api_key = cfg.openai_api_key = ""
            builder = AutonomousBuilder(tmp / "workspace", LLMRouter(cfg))

            game = builder.build_project("build a 3d neon game")
            self.assertTrue(game["ok"])
            self.assertTrue((Path(game["project_dir"]) / "index.html").exists())

            tool = builder.build_project("make a python automation tool")
            self.assertTrue(tool["ok"])
            self.assertTrue((Path(tool["project_dir"]) / "tool.py").exists())

    def test_swarm_runs_offline(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = JarvisConfig.from_env(tmp, load_env=False)
            cfg.provider_order = ["offline"]
            cfg.gemini_api_key = cfg.groq_api_key = cfg.openai_api_key = ""
            llm = LLMRouter(cfg)
            skills = SkillsLoader(tmp, tmp / "skills", tmp / "drafts", tmp / "logs")
            res = MultiAgentSwarm(llm, skills).run("plan notes and then summarize")
            self.assertFalse(res["ok"])
            self.assertGreaterEqual(len(res["steps"]), 2)
            self.assertTrue(all(not step["ok"] for step in res["steps"]))

    def test_proactive_and_background_worker(self):
        mon = ProactiveMonitor(interval_sec=60)
        alerts = mon.evaluate({"battery_pct": 12, "battery_plugged": False, "ram_pct": 92, "cpu_pct": 25, "disk_free_gb": 50})
        self.assertEqual(len(alerts), 2)
        # Cooldown prevents immediate spam
        self.assertEqual(mon.evaluate({"battery_pct": 12, "battery_plugged": False}), [])

        done = []
        bg = BackgroundWorker(max_workers=2, on_complete=lambda j: done.append(j["status"]))
        bg.submit("add", lambda a, b: a + b, 3, 4)
        import time
        for _ in range(30):
            if done:
                break
            time.sleep(0.05)
        bg.shutdown()
        self.assertEqual(done, ["completed"])

    def test_dashboard_and_device_bridge_auth(self):
        with tempfile.TemporaryDirectory() as td:
            dash = StatusDashboard(
                "127.0.0.1",
                0,
                snapshot_fn=lambda: {"skills": [], "memory": {}, "usage": {}, "benchmark": {}, "snapshots": [], "heal_history": []},
                rollback_fn=lambda sid: {"ok": True, "id": sid},
            )
            self.assertTrue(dash.start(open_browser=False))
            try:
                port = dash._server.server_address[1]
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                # Missing CSRF must fail with 403
                req_bad = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/rollback",
                    data=b'{"id":"1"}',
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req_bad, timeout=5)
                self.assertEqual(ctx.exception.code, 403)
                # Valid CSRF succeeds
                req_ok = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/rollback",
                    data=b'{"id":"abc"}',
                    headers={"Content-Type": "application/json", "X-CSRF-Token": dash.csrf_token},
                    method="POST",
                )
                with urllib.request.urlopen(req_ok, timeout=5) as resp:
                    self.assertTrue(json.loads(resp.read().decode())["ok"])
            finally:
                dash.stop()

            bridge = DeviceBridgeServer("127.0.0.1", 0, Path(td), lambda c: f"ack:{c}", token="secret-tok")
            self.assertTrue(bridge.start())
            try:
                bport = bridge._server.server_address[1]
                req = urllib.request.Request(
                    f"http://127.0.0.1:{bport}/command",
                    data=b'{"command":"ping"}',
                    headers={"Content-Type": "application/json", "Authorization": "Bearer secret-tok"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    self.assertEqual(json.loads(resp.read().decode())["reply"], "ack:ping")
            finally:
                bridge.stop()

    def test_mcp_and_voice_pin(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "mcp.json"
            cfg.write_text(json.dumps({"servers": {"demo": {"enabled": True, "command": "echo"}}}), encoding="utf-8")
            self.assertEqual(MCPBridge(cfg).list_enabled_servers(), ["demo"])

            bio = VoiceBiometrics(Path(td), enabled=True, pin="4321")
            self.assertTrue(bio.verify_pin("4321"))
            self.assertFalse(bio.verify_pin("0000"))

            vc = VoiceEngine(JarvisConfig.from_env(Path(td), load_env=False))
            self.assertTrue(vc.matches_wake_word("Hey Jarvis open chrome"))
            self.assertEqual(vc.strip_wake_word("Hey Jarvis open chrome"), "open chrome")


if __name__ == "__main__":
    unittest.main()
