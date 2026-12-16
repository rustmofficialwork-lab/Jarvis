import ast
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TREE = ast.parse((ROOT / "brain.py").read_text(encoding="utf-8"))
FUNCTION = next(
    node for node in TREE.body
    if isinstance(node, ast.FunctionDef) and node.name == "_v2_is_explanatory_request"
)
MODULE = ast.Module(body=[FUNCTION], type_ignores=[])
NAMESPACE = {"re": re}
exec(compile(MODULE, str(ROOT / "brain.py"), "exec"), NAMESPACE)
is_explanatory = NAMESPACE["_v2_is_explanatory_request"]


class RouteGuardTests(unittest.TestCase):
    def test_english_how_question_is_not_an_action(self):
        self.assertTrue(is_explanatory("How do I play music?"))

    def test_hindi_hinglish_instruction_question_is_not_an_action(self):
        self.assertTrue(is_explanatory("Notepad kaise khole?"))

    def test_explanation_request_is_not_an_action(self):
        self.assertTrue(is_explanatory("Explain how to close a browser tab"))

    def test_direct_play_command_is_not_blocked(self):
        self.assertFalse(is_explanatory("Play music"))

    def test_polite_open_command_is_not_blocked(self):
        self.assertFalse(is_explanatory("Can you open calculator?"))

    def test_empty_text_is_not_misclassified(self):
        self.assertFalse(is_explanatory(""))


if __name__ == "__main__":
    unittest.main()
