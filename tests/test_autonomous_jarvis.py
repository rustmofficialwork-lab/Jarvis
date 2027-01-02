"""End-to-end verification tests for JARVIS Next-Level Autonomous Upgrades."""
from __future__ import annotations

import inspect
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from config import JarvisConfig
from core.agent_loop import AutonomousAgentLoop
from core.brain import Brain
from core.dashboard import StatusDashboard
from core.hud import FloatingHUD
from core.memory import MemoryEngine
from core.reflex import ReflexEngine
from core.scheduler import MissionScheduler


class TestAutonomousJarvisUpgrades(unittest.TestCase):
    def test_hud_atomic_resize_prevents_double_orb(self) -> None:
        src = inspect.getsource(FloatingHUD._run_tk)
        # Frame rendering must happen BEFORE root.geometry(next_geom) so Windows never flashes 2 orbs
        render_pos = src.find("_render_hud_banner_pil(")
        geom_pos = src.find("root.geometry(next_geom)")
        self.assertGreater(render_pos, 0)
        self.assertGreater(geom_pos, render_pos)
        self.assertIn("root.after(33, animate)", src)

    def test_dashboard_full_width_modern_layout(self) -> None:
        dash = StatusDashboard(
            host="127.0.0.1",
            port=0,
            snapshot_fn=lambda: {
                "config": {"version": "5.9.1", "cloud_keys_configured": []},
                "providers": {},
                "voice": {"enabled": False},
                "hud": {"enabled": True, "running": True},
            },
            rollback_fn=lambda _: {"ok": True},
        )
        page = dash._render_html()
        self.assertIn("max-width: 1120px", page)
        self.assertIn("minmax(340px, 1fr)", page)

    def test_smart_web_synthesis_no_raw_url_dump(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = JarvisConfig(base_dir=Path(td))
            cfg.groq_api_key = "gsk-test-synth"
            brain = Brain(cfg, MemoryEngine(Path(td) / "jarvis.db"), ReflexEngine())

            fake_llm = MagicMock()
            fake_llm.generate.return_value = SimpleNamespace(
                text="Bitcoin abhi lagbhag $92,000 ke aaspaas trade kar raha hai, jo kal se 2% upar hai.",
                provider="groq",
                error="",
            )
            runtime = SimpleNamespace(llm=fake_llm, hud=MagicMock())

            raw_web = {
                "ok": True,
                "output": "1. BTC Price https://example.com/btc — Bitcoin is at $92,000 (+2%)",
                "results": [
                    {"title": "BTC Live", "snippet": "Bitcoin trades near $92,000 (+2% today) https://example.com/btc"}
                ],
            }
            ans = brain._synthesize_web_result("bitcoin price kya hai", raw_web, runtime)
            self.assertIn("$92,000", ans)
            self.assertNotIn("https://", ans)
            fake_llm.generate.assert_called_once()

            # Offline fallback also strips raw URLs
            cfg.groq_api_key = ""
            offline_ans = brain._synthesize_web_result("bitcoin price", raw_web, runtime)
            self.assertNotIn("https://", offline_ans)

    def test_conditional_alarm_fallback_and_acknowledgment(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "jarvis.db"
            notified: list[str] = []
            executed: list[str] = []
            sched = MissionScheduler(
                db,
                on_notify=notified.append,
                on_execute_command=lambda cmd: (executed.append(cmd), f"Executed: {cmd}")[1],
            )
            base_ts = time.time() + 100.0
            m1 = sched.schedule_mission(
                label="Subah 5 baje uthna",
                trigger_ts=base_ts,
                kind="alarm",
                fallback_command="time batao",
                fallback_delay_sec=300,
            )
            self.assertTrue(m1["ok"])

            # 1. Alarm triggers -> enters ringing, does NOT run fallback yet
            ev1 = sched.tick(now=base_ts + 1)
            self.assertEqual(ev1[0]["event"], "alarm_ringing")
            self.assertEqual(executed, [])

            # 2. User does NOT respond for 300s -> autonomous fallback executes!
            ev2 = sched.tick(now=base_ts + 305)
            self.assertEqual(ev2[0]["event"], "fallback_executed")
            self.assertEqual(executed, ["time batao"])

            # 3. Second alarm where user says "uth gaya" -> fallback is cancelled!
            m2 = sched.schedule_mission(
                label="Meeting alarm",
                trigger_ts=base_ts + 500,
                kind="alarm",
                fallback_command="open notepad",
                fallback_delay_sec=60,
            )
            self.assertTrue(m2["ok"])
            sched.tick(now=base_ts + 501)
            acked = sched.acknowledge_active_alarms()
            self.assertEqual(acked, 1)
            ev3 = sched.tick(now=base_ts + 600)
            self.assertEqual(ev3, [])
            self.assertEqual(executed, ["time batao"])

    def test_reflex_parses_conditional_hinglish_alarm(self) -> None:
        reflex = ReflexEngine()
        m = reflex.match("subah 5 baje utha dena, agar main na uthu toh time batao")
        self.assertIsNotNone(m)
        assert m is not None
        self.assertEqual(m.skill, "timer_skill")
        self.assertEqual(m.action, "set_alarm")
        self.assertEqual(m.params.get("fallback_command"), "time batao")

        ack = reflex.match("main uth gaya")
        self.assertIsNotNone(ack)
        assert ack is not None
        self.assertEqual(ack.action, "acknowledge_alarm")

    def test_autonomous_agent_loop_observe_think_act_verify(self) -> None:
        loop = AutonomousAgentLoop(max_steps=4)
        fake_llm = MagicMock()
        fake_llm.generate.side_effect = [
            SimpleNamespace(
                text='{"done": false, "action": "skill", "params": {"skill": "system_skill", "action": "get_time", "args": {}}, "reason": "Check time"}',
                provider="groq",
            ),
            SimpleNamespace(
                text='{"done": true, "summary": "Time check karke verify kar liya Boss."}',
                provider="groq",
            ),
        ]
        fake_skills = MagicMock()
        fake_skills.execute.return_value = {"ok": True, "output": "Abhi time hai 10:00 AM."}
        runtime = SimpleNamespace(
            llm=fake_llm,
            skills=fake_skills,
            skill_context=lambda: {},
        )
        statuses: list[str] = []
        res = loop.run("time check karo", runtime=runtime, on_status=statuses.append)
        self.assertTrue(res["ok"])
        self.assertIn("verify kar liya", str(res["output"]))
        self.assertEqual(len(res["steps"]), 1)
        self.assertTrue(any("Step 1/" in s for s in statuses))

        # Safety policy blocks destructive autonomous goals
        blocked = loop.run("rm -rf / everything", runtime=runtime)
        self.assertFalse(blocked["ok"])

    def test_runtime_unlock_and_retire_on_permission_error(self) -> None:
        from unittest.mock import patch
        import bootstrap_launcher

        with tempfile.TemporaryDirectory() as td:
            rt = Path(td) / "runtime"
            (rt / "Scripts").mkdir(parents=True)
            (rt / "Scripts" / "pythonw.exe").write_bytes(b"locked")

            # Simulate Windows holding a lock so rmtree cannot remove runtime;
            # _clear_or_retire_runtime_dir must retire (rename) it aside cleanly.
            with patch.object(bootstrap_launcher.shutil, "rmtree", lambda *a, **k: None), \
                 patch.object(bootstrap_launcher.time, "sleep", lambda *a, **k: None):
                bootstrap_launcher._clear_or_retire_runtime_dir(rt)

            self.assertFalse(rt.exists())
            retired = list(Path(td).glob("runtime.old.*"))
            self.assertEqual(len(retired), 1)
            self.assertTrue((retired[0] / "Scripts" / "pythonw.exe").exists())

        # Also verify Inno Setup script includes StopRunningJarvisRuntime hook
        iss = (Path(__file__).resolve().parents[1] / "installer" / "windows" / "jarvis_setup.iss").read_text(encoding="utf-8")
        self.assertIn("StopRunningJarvisRuntime", iss)
        self.assertIn("PrepareToInstall", iss)


if __name__ == "__main__":
    unittest.main()
