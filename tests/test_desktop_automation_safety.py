import ast
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "brain.py").read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)


def _function(name):
    return next(
        node for node in TREE.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
    )


class DesktopAutomationSafetyTests(unittest.TestCase):
    def test_brain_does_not_execute_shell_command_strings(self):
        for node in ast.walk(TREE):
            if not isinstance(node, ast.Call):
                continue
            if isinstance(node.func, ast.Attribute) and node.func.attr == "Popen":
                self.assertFalse(
                    any(keyword.arg == "shell" and isinstance(keyword.value, ast.Constant) and keyword.value.value is True
                        for keyword in node.keywords),
                    "Popen(shell=True) is not allowed in the command execution layer",
                )

    def test_ui_typing_requires_a_successfully_matched_target(self):
        fn = _function("ui_automate_element")
        success_branch = next(
            node for node in ast.walk(fn)
            if isinstance(node, ast.If)
            and isinstance(node.test, ast.Call)
            and isinstance(node.test.func, ast.Attribute)
            and node.test.func.attr == "startswith"
        )
        typed_calls = [
            node for node in ast.walk(success_branch)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "dictate_text_into_active_window"
        ]
        self.assertEqual(len(typed_calls), 1)
        all_type_calls = [
            node for node in ast.walk(fn)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "dictate_text_into_active_window"
        ]
        self.assertEqual(
            len(all_type_calls), len(typed_calls),
            "Typing must only occur inside the successful target-match branch",
        )

    def test_ui_automation_skips_disabled_controls(self):
        fn = _function("ui_automate_element")
        source_segment = ast.get_source_segment(SOURCE, fn)
        self.assertIn("$el.Current.IsEnabled", source_segment)
        self.assertIn("if (-not $el.Current.IsEnabled) { continue };", source_segment)


    def test_ui_automation_rejects_equal_score_ambiguous_targets(self):
        fn = _function("ui_automate_element")
        source_segment = ast.get_source_segment(SOURCE, fn)
        self.assertIn("$bestAmbiguous = $false", source_segment)
        self.assertIn("$sc -eq $bestScore -and $sc -gt 0", source_segment)
        self.assertIn("Write-Output 'AMBIGUOUS'", source_segment)
        self.assertIn("nothing was clicked or typed", source_segment)

    def test_launcher_fallback_uses_startfile_not_shell(self):
        fn = _function("_launch_executable_safe")
        calls = [
            node for node in ast.walk(fn)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        ]
        self.assertTrue(any(node.func.attr == "startfile" for node in calls))
        self.assertFalse(any(
            node.func.attr == "Popen"
            and any(k.arg == "shell" and isinstance(k.value, ast.Constant) and k.value.value is True for k in node.keywords)
            for node in calls
        ))


if __name__ == "__main__":
    unittest.main()
