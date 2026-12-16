import ast
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "main.py").read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)


def _method(class_name, method_name):
    cls = next(node for node in TREE.body if isinstance(node, ast.ClassDef) and node.name == class_name)
    return next(node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name == method_name)


class MicrophoneRecoveryTests(unittest.TestCase):
    def test_microphone_loop_retries_after_stream_failure(self):
        fn = _method("JarvisOrb", "_mic_loop")
        self.assertTrue(any(isinstance(node, ast.While) for node in fn.body))
        handlers = [node for node in ast.walk(fn) if isinstance(node, ast.ExceptHandler)]
        retry_handler = next(
            (handler for handler in handlers if any(
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "wait"
                for node in ast.walk(handler)
            )),
            None,
        )
        self.assertIsNotNone(retry_handler, "Microphone errors must wait and retry rather than permanently kill the thread")
        self.assertTrue(any(
            isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Attribute) and t.attr == "mic_available" for t in node.targets)
            and isinstance(node.value, ast.Constant)
            and node.value.value is False
            for node in ast.walk(retry_handler)
        ))

    def test_microphone_status_is_exposed_in_tooltip(self):
        fn = _method("JarvisOrb", "_tick")
        self.assertTrue(any(
            isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "mic_status" for t in node.targets)
            for node in ast.walk(fn)
        ))
        self.assertIn("Mic unavailable; retrying", SOURCE)


if __name__ == "__main__":
    unittest.main()
