import ast
import json
import math
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TREE = ast.parse((ROOT / "brain.py").read_text(encoding="utf-8"))
NAMES = {"_load_persisted_timers", "_save_persisted_timers", "add_timer"}
FUNCTIONS = [
    node for node in TREE.body
    if isinstance(node, ast.FunctionDef) and node.name in NAMES
]
MODULE = ast.Module(body=FUNCTIONS, type_ignores=[])


class TimerConcurrencyTests(unittest.TestCase):

    def test_corrupt_timer_records_are_ignored(self):
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "timers.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump([
                    {"end_ts": "not-a-time", "label": "bad"},
                    {"end_ts": float("inf"), "label": "infinite"},
                    {"end_ts": 1234, "label": " " + ("x" * 200) + " "},
                    None,
                ], handle)
            namespace = {
                "json": json,
                "math": math,
                "os": os,
                "TIMERS_PATH": path,
            }
            exec(compile(MODULE, str(ROOT / "brain.py"), "exec"), namespace)
            timers = namespace["_load_persisted_timers"]()
            self.assertEqual(len(timers), 1)
            self.assertEqual(timers[0]["end_ts"], 1234.0)
            self.assertEqual(len(timers[0]["label"]), 120)

    def test_corrupt_habit_sections_are_normalized(self):
        source = (ROOT / "brain.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        loader = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "_load_habits"
        )
        module = ast.Module(body=[loader], type_ignores=[])
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "habits.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({
                    "paths": ["bad"],
                    "apps": {"valid": {"count": 2}, "bad": "not-an-object"},
                    "workflows": {"good": "open browser", "bad": {"steps": []}},
                }, handle)
            namespace = {"os": os, "json": json, "math": math, "HABITS_PATH": path}
            exec(compile(module, str(ROOT / "brain.py"), "exec"), namespace)
            result = namespace["_load_habits"]()
            self.assertEqual(result["paths"], {})
            self.assertEqual(result["apps"]["valid"]["count"], 2)
            self.assertNotIn("bad", result["apps"])
            self.assertEqual(result["workflows"], {"good": "open browser"})


    def test_malformed_habit_counters_and_timestamps_are_sanitized(self):
        source = (ROOT / "brain.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        loader = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "_load_habits"
        )
        module = ast.Module(body=[loader], type_ignores=[])
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "habits.json")
            with open(path, "w", encoding="utf-8") as handle:
                json.dump({
                    "paths": {"C:/project": {"count": "oops", "ts": float("inf"), "hour": "bad"}},
                    "apps": {"editor": {"count": -9, "ts": "NaN"}},
                    "workflows": {"huge": "x" * 6000},
                }, handle)
            namespace = {"os": os, "json": json, "math": math, "HABITS_PATH": path}
            exec(compile(module, str(ROOT / "brain.py"), "exec"), namespace)
            result = namespace["_load_habits"]()
            self.assertEqual(result["paths"]["C:/project"]["count"], 0)
            self.assertEqual(result["paths"]["C:/project"]["ts"], 0.0)
            self.assertEqual(result["paths"]["C:/project"]["hour"], 0)
            self.assertEqual(result["apps"]["editor"]["count"], 0)
            self.assertEqual(result["apps"]["editor"]["ts"], 0.0)
            self.assertEqual(len(result["workflows"]["huge"]), 4000)

    def test_concurrent_timer_additions_are_not_lost(self):
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "timers.json")

            def atomic_write(target, data):
                temp = target + ".tmp"
                with open(temp, "w", encoding="utf-8") as handle:
                    json.dump(data, handle)
                os.replace(temp, target)
                return True

            namespace = {
                "json": json,
                "math": math,
                "os": os,
                "time": time,
                "threading": threading,
                "TIMERS_PATH": path,
                "_JSON_WRITE_LOCK": threading.RLock(),
                "_atomic_write_json": atomic_write,
            }
            exec(compile(MODULE, str(ROOT / "brain.py"), "exec"), namespace)
            add_timer = namespace["add_timer"]
            threads = [
                threading.Thread(target=add_timer, args=(60, f"timer-{i}"))
                for i in range(24)
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=3)
            self.assertTrue(all(not thread.is_alive() for thread in threads))
            with open(path, "r", encoding="utf-8") as handle:
                timers = json.load(handle)
            self.assertEqual(len(timers), 24)
            self.assertEqual({item["label"] for item in timers}, {f"timer-{i}" for i in range(24)})


if __name__ == "__main__":
    unittest.main()
