import ast
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "brain.py").read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)
FUNCTIONS = [
    node for node in TREE.body
    if isinstance(node, ast.FunctionDef)
    and node.name in ("_action_is_explicitly_negated", "_action_payload_matches_request", "_llm_action_authorized")
]
MODULE = ast.Module(body=FUNCTIONS, type_ignores=[])
NAMESPACE = {"re": re}
exec(compile(MODULE, str(ROOT / "brain.py"), "exec"), NAMESPACE)
authorize = NAMESPACE["_llm_action_authorized"]


class ActionAuthorizationTests(unittest.TestCase):
    def test_explicit_open_command_is_allowed(self):
        self.assertTrue(authorize("OPEN", "calculator", "Please open calculator"))

    def test_question_about_opening_is_not_executed(self):
        self.assertFalse(authorize("OPEN", "calculator", "How do I open calculator?"))

    def test_explicit_typing_command_is_allowed(self):
        self.assertTrue(authorize("TYPE", "hello", "Please type hello in Notepad"))

    def test_typing_instruction_request_is_not_executed(self):
        self.assertFalse(authorize("TYPE", "hello", "Explain how to type in Notepad"))


    def test_explicit_negation_blocks_open(self):
        self.assertFalse(authorize("OPEN", "chrome", "I don't want you to open Chrome"))

    def test_explicit_negation_blocks_typing_only(self):
        self.assertFalse(authorize("TYPE", "hello", "Open Notepad but don't type anything"))
        self.assertTrue(authorize("OPEN", "notepad", "Open Notepad but don't type anything"))

    def test_hindi_negation_blocks_open(self):
        self.assertFalse(authorize("OPEN", "chrome", "Chrome mat kholo"))

    def test_negated_system_action_is_blocked(self):
        self.assertFalse(authorize("SYS", "new_tab", "Don't open a new tab"))

    def test_close_requires_explicit_request(self):
        self.assertTrue(authorize("CLOSE", "Notepad", "Close Notepad"))
        self.assertFalse(authorize("CLOSE", "Notepad", "Notepad is not responding"))

    def test_system_action_must_match_requested_action(self):
        self.assertTrue(authorize("SYS", "vol_up", "Increase volume"))
        self.assertFalse(authorize("SYS", "next", "What should I do next?"))

    def test_memory_requires_memory_intent(self):
        self.assertTrue(authorize("REMEMBER", "prefers dark mode", "Remember that I prefer dark mode"))
        self.assertFalse(authorize("REMEMBER", "save file", "Save this file"))

    def test_empty_or_unknown_intent_is_denied(self):
        self.assertFalse(authorize("OPEN", "browser", ""))
        self.assertFalse(authorize("UNKNOWN", "anything", "Do it"))

    def test_open_payload_must_match_requested_app(self):
        self.assertTrue(authorize("OPEN", "calculator", "Please open calculator"))
        self.assertFalse(authorize("OPEN", "powershell", "Please open calculator"))

    def test_close_payload_must_match_requested_app(self):
        self.assertTrue(authorize("CLOSE", "Notepad", "Close Notepad"))
        self.assertFalse(authorize("CLOSE", "Chrome", "Close Notepad"))

    def test_browser_alias_is_supported(self):
        self.assertTrue(authorize("OPEN", "chrome", "Open browser"))
        self.assertTrue(authorize("OPEN", "browser", "Open Chrome"))

    def test_type_payload_must_match_requested_text(self):
        self.assertTrue(authorize("TYPE", "hello", "Please type hello in Notepad"))
        self.assertFalse(authorize("TYPE", "delete all files", "Please type hello in Notepad"))

    def test_search_payload_must_match_query(self):
        self.assertTrue(authorize("SEARCH", "cats", "Search for cats"))
        self.assertFalse(authorize("SEARCH", "bank password", "Search for cats"))

    def test_find_payload_must_match_requested_item(self):
        self.assertTrue(authorize("FIND", "project report", "Find project report"))
        self.assertFalse(authorize("FIND", "private photos", "Find project report"))


if __name__ == "__main__":
    unittest.main()
