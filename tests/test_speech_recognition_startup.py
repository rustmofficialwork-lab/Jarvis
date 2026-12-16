import ast
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "main.py").read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)


def _method(class_name, method_name):
    cls = next(node for node in TREE.body if isinstance(node, ast.ClassDef) and node.name == class_name)
    return next(node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name == method_name)


class SpeechRecognitionStartupTests(unittest.TestCase):
    def test_whisper_initialization_failure_is_caught(self):
        init = _method("JarvisOrb", "__init__")
        whisper_calls = [
            node for node in ast.walk(init)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "WhisperModel"
        ]
        self.assertEqual(len(whisper_calls), 1)
        self.assertTrue(any(
            isinstance(node, ast.Try)
            and any(
                isinstance(call, ast.Call)
                and isinstance(call.func, ast.Name)
                and call.func.id == "WhisperModel"
                for call in ast.walk(node)
            )
            and bool(node.handlers)
            for node in ast.walk(init)
        ), "Whisper initialization must fail gracefully instead of aborting the UI startup")

    def test_listening_is_blocked_when_transcription_is_unavailable(self):
        fn = _method("JarvisOrb", "start_listening")
        self.assertTrue(any(
            isinstance(node, ast.If)
            and isinstance(node.test, ast.Compare)
            and isinstance(node.test.left, ast.Attribute)
            and node.test.left.attr == "whisper_model"
            for node in ast.walk(fn)
        ))

    def test_transcription_availability_is_reported(self):
        fn = _method("JarvisOrb", "_tick")
        self.assertIn("Speech recognition unavailable", SOURCE)
        self.assertTrue(any(
            isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == "speech_status" for target in node.targets)
            for node in ast.walk(fn)
        ))


if __name__ == "__main__":
    unittest.main()
