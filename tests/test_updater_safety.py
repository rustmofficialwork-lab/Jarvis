import ast
import os
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TREE = ast.parse((ROOT / "updater.py").read_text(encoding="utf-8"))
FUNCTION = next(
    node for node in TREE.body
    if isinstance(node, ast.FunctionDef) and node.name == "_safe_update_target"
)
MODULE = ast.Module(body=[FUNCTION], type_ignores=[])


class UpdaterPathSafetyTests(unittest.TestCase):
    def test_valid_nested_path_stays_inside_install_root(self):
        with tempfile.TemporaryDirectory() as root:
            namespace = {"os": os, "BASE_DIR": root}
            exec(compile(MODULE, str(ROOT / "updater.py"), "exec"), namespace)
            target = namespace["_safe_update_target"]("tests/new_test.py")
            self.assertEqual(target, os.path.join(root, "tests", "new_test.py"))

    def test_parent_traversal_is_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            namespace = {"os": os, "BASE_DIR": root}
            exec(compile(MODULE, str(ROOT / "updater.py"), "exec"), namespace)
            with self.assertRaises(ValueError):
                namespace["_safe_update_target"]("../outside.py")

    def test_windows_style_traversal_is_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            namespace = {"os": os, "BASE_DIR": root}
            exec(compile(MODULE, str(ROOT / "updater.py"), "exec"), namespace)
            with self.assertRaises(ValueError):
                namespace["_safe_update_target"](r"..\\outside.py")

    def test_absolute_path_is_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            namespace = {"os": os, "BASE_DIR": root}
            exec(compile(MODULE, str(ROOT / "updater.py"), "exec"), namespace)
            with self.assertRaises(ValueError):
                namespace["_safe_update_target"](os.path.abspath("outside.py"))


if __name__ == "__main__":
    unittest.main()
