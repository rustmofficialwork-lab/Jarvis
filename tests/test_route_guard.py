import ast
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TREE = ast.parse((ROOT / "brain.py").read_text(encoding="utf-8"))
FUNCTIONS = [
    node for node in TREE.body
    if isinstance(node, ast.FunctionDef)
    and node.name in (
        "_action_is_explicitly_negated",
        "_v2_is_explanatory_request",
        "_v2_has_negated_action_request",
    )
]
MODULE = ast.Module(body=FUNCTIONS, type_ignores=[])
NAMESPACE = {"re": re}
exec(compile(MODULE, str(ROOT / "brain.py"), "exec"), NAMESPACE)
is_explanatory = NAMESPACE["_v2_is_explanatory_request"]
has_negated_action = NAMESPACE["_v2_has_negated_action_request"]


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


    def test_negative_open_instruction_is_detected(self):
        self.assertTrue(has_negated_action("Don't open Chrome"))

    def test_negative_action_does_not_hide_a_positive_command_keyword(self):
        self.assertTrue(has_negated_action("Open Notepad but don't type anything"))

    def test_normal_open_command_is_not_negative(self):
        self.assertFalse(has_negated_action("Please open Chrome"))

    def test_hindi_negative_open_command_is_detected(self):
        self.assertTrue(has_negated_action("Chrome mat kholo"))

    def test_empty_text_is_not_misclassified(self):
        self.assertFalse(is_explanatory(""))


if __name__ == "__main__":
    unittest.main()
