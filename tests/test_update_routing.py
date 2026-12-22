import ast
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BRAIN = (ROOT / "brain.py").read_text(encoding="utf-8")
UPDATER = (ROOT / "updater.py").read_text(encoding="utf-8")


class UpdateRoutingTests(unittest.TestCase):
    def test_voice_commands_reach_update_handler(self):
        tree = ast.parse(BRAIN)
        fn = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                  and node.name == "_try_single_reflex")
        source = ast.get_source_segment(BRAIN, fn) or ""
        self.assertIn("check_and_apply_update", source)
        self.assertIn('"jarvis update"', source)

    def test_portable_build_does_not_claim_source_update_was_applied(self):
        tree = ast.parse(UPDATER)
        fn = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                  and node.name == "check_and_apply_update")
        source = ast.get_source_segment(UPDATER, fn) or ""
        self.assertIn('getattr(sys, "frozen", False)', source)
        self.assertIn("jarvis-portable-v", source)
        self.assertIn("replace your current file", source)


if __name__ == "__main__":
    unittest.main()
