import ast
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "local_llm.py").read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)
HELPER = next(
    node for node in TREE.body
    if isinstance(node, ast.FunctionDef) and node.name == "_option_or_default"
)
NAMESPACE = {}
exec(compile(ast.Module(body=[HELPER], type_ignores=[]), "local_llm.py", "exec"), NAMESPACE)


class LocalLLMOptionTests(unittest.TestCase):
    def test_zero_temperature_is_preserved(self):
        self.assertEqual(NAMESPACE["_option_or_default"]({"temperature": 0.0}, "temperature", 0.3), 0.0)

    def test_zero_numeric_option_is_preserved(self):
        self.assertEqual(NAMESPACE["_option_or_default"]({"num_predict": 0}, "num_predict", 140), 0)

    def test_missing_or_none_option_uses_default(self):
        helper = NAMESPACE["_option_or_default"]
        self.assertEqual(helper({}, "temperature", 0.3), 0.3)
        self.assertEqual(helper({"temperature": None}, "temperature", 0.3), 0.3)

    def test_both_generation_paths_use_zero_safe_option_helper(self):
        stream = next(node for node in TREE.body if isinstance(node, ast.FunctionDef) and node.name == "_ollama_stream")
        chat = next(node for node in TREE.body if isinstance(node, ast.FunctionDef) and node.name == "chat")
        stream_source = ast.get_source_segment(SOURCE, stream)
        chat_source = ast.get_source_segment(SOURCE, chat)
        self.assertIn('_option_or_default(options, "temperature", 0.3)', stream_source)
        self.assertIn('_option_or_default(opts, "temperature", 0.3)', chat_source)


if __name__ == "__main__":
    unittest.main()
