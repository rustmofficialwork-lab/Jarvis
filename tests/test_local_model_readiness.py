import ast
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "brain.py").read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)


class LocalModelReadinessTests(unittest.TestCase):
    def test_no_ollama_runtime_dependency_remains(self):
        self.assertNotIn("ensure_ollama_running", SOURCE)
        self.assertIn("def ensure_local_model_ready", SOURCE)

    def test_gemini_failure_falls_back_to_local_model_check(self):
        fallback = next(
            node for node in ast.walk(TREE)
            if isinstance(node, ast.If)
            and isinstance(node.test, ast.BoolOp)
            and any(
                isinstance(value, ast.Call)
                and isinstance(value.func, ast.Name)
                and value.func.id == "ensure_local_model_ready"
                for value in node.test.values
            )
        )
        self.assertIsNotNone(fallback)


if __name__ == "__main__":
    unittest.main()
