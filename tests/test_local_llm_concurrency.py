import ast
import threading
import time
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TREE = ast.parse((ROOT / "local_llm.py").read_text(encoding="utf-8"))
FUNCTIONS = [
    node for node in TREE.body
    if isinstance(node, ast.FunctionDef) and node.name in {"chat", "_ollama_stream", "_option_or_default"}
]
MODULE = ast.Module(body=FUNCTIONS, type_ignores=[])


class FakeModel:
    def __init__(self):
        self.active = 0
        self.max_active = 0
        self.guard = threading.Lock()
        self.stream_closed = False

    def create_chat_completion(self, **kwargs):
        if kwargs.get("stream"):
            def tokens():
                try:
                    yield {"choices": [{"delta": {"content": "hello"}}]}
                    yield {"choices": [{"delta": {"content": " world"}}]}
                finally:
                    self.stream_closed = True
            return tokens()
        with self.guard:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        time.sleep(0.04)
        with self.guard:
            self.active -= 1
        return {"choices": [{"message": {"content": "ok"}}]}


class LocalLLMConcurrencyTests(unittest.TestCase):
    def _namespace(self, model, lock):
        namespace = {"get_llm": lambda: model, "_llm_lock": lock, "json": __import__("json")}
        exec(compile(MODULE, str(ROOT / "local_llm.py"), "exec"), namespace)
        return namespace

    def test_non_streaming_completions_are_serialized(self):
        lock = threading.RLock()
        model = FakeModel()
        chat = self._namespace(model, lock)["chat"]
        threads = [threading.Thread(target=chat) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=2)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(model.max_active, 1)

    def test_closing_stream_closes_underlying_model_iterator_and_unlocks(self):
        lock = threading.RLock()
        model = FakeModel()
        stream = self._namespace(model, lock)["_ollama_stream"](model, [], {})
        next(stream)
        stream.close()
        self.assertTrue(model.stream_closed)
        self.assertTrue(lock.acquire(blocking=False))
        lock.release()


if __name__ == "__main__":
    unittest.main()
