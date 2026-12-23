import ast
import json
import re
import tempfile
import unittest
from types import SimpleNamespace
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TREE = ast.parse((ROOT / "brain.py").read_text(encoding="utf-8"))
LOADER = next(node for node in TREE.body if isinstance(node, ast.FunctionDef) and node.name == "load_config")
MODULE = ast.Module(body=[LOADER], type_ignores=[])


class ConfigValidationTests(unittest.TestCase):
    def test_invalid_persisted_settings_fall_back_safely(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "config.json"
            path.write_text(json.dumps({
                "orb_pos": ["bad", None],
                "wake_word_enabled": "false",
                "autopilot_enabled": None,
                "ollama_model": " " + ("x" * 200),
                "kokoro_voice": ["unexpected"],
                "gemini_api_key": 123,
            }), encoding="utf-8")
            namespace = {"os": __import__("os"), "json": json, "re": re, "CONFIG_PATH": str(path), "local_llm": SimpleNamespace(MODEL_TAG="qwen2.5:0.5b")}
            exec(compile(MODULE, str(ROOT / "brain.py"), "exec"), namespace)
            cfg = namespace["load_config"]()
            self.assertIsNone(cfg["orb_pos"])
            self.assertIs(cfg["wake_word_enabled"], True)
            self.assertIs(cfg["autopilot_enabled"], True)
            self.assertEqual(cfg["ollama_model"], "qwen2.5:0.5b")
            self.assertEqual(cfg["kokoro_voice"], "am_michael")
            self.assertEqual(cfg["gemini_api_key"], "")

    def test_valid_negative_monitor_coordinates_are_preserved(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "config.json"
            path.write_text(json.dumps({"orb_pos": [-1920, 120]}), encoding="utf-8")
            namespace = {"os": __import__("os"), "json": json, "re": re, "CONFIG_PATH": str(path), "local_llm": SimpleNamespace(MODEL_TAG="qwen2.5:0.5b")}
            exec(compile(MODULE, str(ROOT / "brain.py"), "exec"), namespace)
            self.assertEqual(namespace["load_config"]()["orb_pos"], [-1920, 120])


if __name__ == "__main__":
    unittest.main()
