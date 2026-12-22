import ast
import re
import unittest
from pathlib import Path
from unittest.mock import Mock


ROOT = Path(__file__).resolve().parents[1]
TREE = ast.parse((ROOT / "brain.py").read_text(encoding="utf-8"))
FUNCTION = next(
    node for node in TREE.body
    if isinstance(node, ast.FunctionDef) and node.name == "_v2_launch_app"
)
MODULE = ast.Module(body=[FUNCTION], type_ignores=[])


class V2BrowserLaunchTests(unittest.TestCase):
    def _router(self, open_target):
        namespace = {
            "re": re,
            "_v2_os": __import__("os"),
            "_v2_sub": __import__("subprocess"),
            "_v2_wb": __import__("webbrowser"),
            "open_target_app_or_site": open_target,
        }
        exec(compile(MODULE, str(ROOT / "brain.py"), "exec"), namespace)
        return namespace["_v2_launch_app"]

    def test_chrome_uses_verified_windows_launcher(self):
        open_target = Mock(return_value="Opening Chrome.")
        self.assertTrue(self._router(open_target)("chrome"))
        open_target.assert_called_once_with("chrome")

    def test_browser_alias_uses_verified_windows_launcher(self):
        open_target = Mock(return_value="Opening Chrome.")
        self.assertTrue(self._router(open_target)("browser"))
        open_target.assert_called_once_with("chrome")

    def test_common_windows_apps_use_verified_launcher(self):
        open_target = Mock(return_value="Opening Notepad.")
        self.assertTrue(self._router(open_target)("notepad"))
        open_target.assert_called_once_with("notepad")

    def test_office_apps_use_verified_installation_paths(self):
        for app in ("word", "excel", "powerpoint"):
            with self.subTest(app=app):
                open_target = Mock(return_value=f"Opening {app}.")
                self.assertTrue(self._router(open_target)(app))
                open_target.assert_called_once_with(app)

    def test_failed_browser_launch_is_reported_as_failure(self):
        open_target = Mock(return_value="Could not open Chrome.")
        self.assertFalse(self._router(open_target)("chrome"))

    def test_unknown_app_is_not_opened(self):
        open_target = Mock()
        self.assertFalse(self._router(open_target)("unknown application"))
        open_target.assert_not_called()


if __name__ == "__main__":
    unittest.main()
