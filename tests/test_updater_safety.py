import ast
import os
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TREE = ast.parse((ROOT / "updater.py").read_text(encoding="utf-8"))
FUNCTIONS = [
    node for node in TREE.body
    if isinstance(node, ast.FunctionDef) and node.name in ("_safe_update_target", "_apply_staged_update")
]
MODULE = ast.Module(body=FUNCTIONS, type_ignores=[])


class UpdaterPathSafetyTests(unittest.TestCase):
    def test_valid_nested_path_stays_inside_install_root(self):
        with tempfile.TemporaryDirectory() as root:
            namespace = {"os": os, "BASE_DIR": root}
            exec(compile(MODULE, str(ROOT / "updater.py"), "exec"), namespace)
            target = namespace["_safe_update_target"]("tests/new_test.py")
            self.assertEqual(target, os.path.realpath(os.path.join(root, "tests", "new_test.py")))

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


    def test_failed_multi_file_update_rolls_back_prior_replacements(self):
        import shutil

        with tempfile.TemporaryDirectory() as root:
            stage = os.path.join(root, "stage")
            download = os.path.join(stage, "download")
            os.makedirs(download)
            target = os.path.join(root, "brain.py")
            with open(target, "w", encoding="utf-8") as handle:
                handle.write("old")
            with open(os.path.join(download, "brain.py"), "w", encoding="utf-8") as handle:
                handle.write("new")
            namespace = {"os": os, "shutil": shutil, "BASE_DIR": root}
            exec(compile(MODULE, str(ROOT / "updater.py"), "exec"), namespace)
            with self.assertRaises(FileNotFoundError):
                namespace["_apply_staged_update"](stage, ["brain.py", "missing.py"])
            with open(target, "r", encoding="utf-8") as handle:
                self.assertEqual(handle.read(), "old")

    def test_absolute_path_is_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            namespace = {"os": os, "BASE_DIR": root}
            exec(compile(MODULE, str(ROOT / "updater.py"), "exec"), namespace)
            with self.assertRaises(ValueError):
                namespace["_safe_update_target"](os.path.abspath("outside.py"))


if __name__ == "__main__":
    unittest.main()
