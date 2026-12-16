import ast
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TREE = ast.parse((ROOT / "brain.py").read_text(encoding="utf-8"))
HELPER = next(
    node for node in TREE.body
    if isinstance(node, ast.FunctionDef) and node.name == "_close_stream_iterator"
)
STREAM = next(
    node for node in TREE.body
    if isinstance(node, ast.FunctionDef) and node.name == "stream_gemma_sentences"
)
CONSUMER = next(
    node for node in ast.walk(STREAM)
    if isinstance(node, ast.FunctionDef) and node.name == "_consume_stream"
)


class StreamCleanupTests(unittest.TestCase):
    def test_closing_stream_iterator_releases_generator(self):
        closed = []

        def tokens():
            try:
                yield "first"
                yield "second"
            finally:
                closed.append(True)

        namespace = {}
        exec(compile(ast.Module(body=[HELPER], type_ignores=[]), str(ROOT / "brain.py"), "exec"), namespace)
        iterator = tokens()
        next(iterator)
        namespace["_close_stream_iterator"](iterator)
        self.assertEqual(closed, [True])

    def test_stream_consumer_closes_underlying_iterator_in_finally(self):
        final_calls = [
            node for node in CONSUMER.body
            if isinstance(node, ast.Try) and node.finalbody
        ]
        self.assertTrue(final_calls)
        self.assertTrue(any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "_close_stream_iterator"
            for node in ast.walk(ast.Module(body=final_calls[0].finalbody, type_ignores=[]))
        ))


if __name__ == "__main__":
    unittest.main()
