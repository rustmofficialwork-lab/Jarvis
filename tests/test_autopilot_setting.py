import ast
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "main.py").read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)


class AutopilotSettingTests(unittest.TestCase):
    def test_existing_autopilot_setting_controls_planner(self):
        function = next(
            node for node in TREE.body
            if isinstance(node, ast.FunctionDef) and node.name == "_run_qwen_multi_step_plan"
        )
        source = ast.get_source_segment(SOURCE, function) or ""
        self.assertIn('load_config().get("autopilot_enabled", True)', source)
        self.assertIn("return None", source)

    def test_orb_menu_exposes_autopilot_toggle(self):
        self.assertIn("Multi-step Autopilot:", SOURCE)
        self.assertIn('save_config_value("autopilot_enabled", nxt)', SOURCE)


if __name__ == "__main__":
    unittest.main()
