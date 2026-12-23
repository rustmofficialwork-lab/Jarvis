import ast
import json
import types
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
LOCAL_TREE = ast.parse((ROOT / "local_llm.py").read_text(encoding="utf-8"))
BRAIN_TREE = ast.parse((ROOT / "brain.py").read_text(encoding="utf-8"))


def _attribute_assignments(tree):
    found = []
    for node in ast.walk(tree):
        targets = []
        if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        for target in targets:
            for item in ast.walk(target):
                if (
                    isinstance(item, ast.Attribute)
                    and isinstance(item.value, ast.Name)
                    and item.value.id == "requests"
                    and item.attr in {"get", "post"}
                ):
                    found.append(item.attr)
    return found


HTTP_NODES = [
    node for node in LOCAL_TREE.body
    if isinstance(node, (ast.FunctionDef, ast.ClassDef))
    and getattr(node, "name", "") in {
        "_LocalOllamaResponse", "_is_local_ollama", "request_get", "request_post"
    }
]


class LocalLLMHttpIsolationTests(unittest.TestCase):
    def _transport(self):
        calls = []
        remote_get = object()
        remote_post = object()
        fake_requests = types.SimpleNamespace(HTTPError=RuntimeError)
        namespace = {
            "requests": fake_requests,
            "MODEL_TAG": "qwen2.5:0.5b",
            "json": json,
            "_orig_get": lambda *a, **k: (calls.append(("get", a, k)) or remote_get),
            "_orig_post": lambda *a, **k: (calls.append(("post", a, k)) or remote_post),
            "chat": lambda **kw: {"message": {"content": "local chat"}, "done": True},
            "generate": lambda **kw: {"response": "local generate", "done": True},
        }
        module = ast.Module(body=HTTP_NODES, type_ignores=[])
        exec(compile(module, str(ROOT / "local_llm.py"), "exec"), namespace)
        return namespace, calls, remote_get, remote_post

    def test_remote_get_is_forwarded_without_interception(self):
        namespace, calls, remote_get, _ = self._transport()
        result = namespace["request_get"]("https://example.com", timeout=2)
        self.assertIs(result, remote_get)
        self.assertEqual(calls[0][0], "get")

    def test_only_exact_local_origin_is_intercepted(self):
        namespace, calls, _, remote_post = self._transport()
        for url in (
            "https://example.com/?next=http://127.0.0.1:11434/api/chat",
            "http://127.0.0.1.evil.example:11434/api/chat",
            "http://localhost.evil.example:11434/api/chat",
            "http://localhost:11435/api/chat",
        ):
            with self.subTest(url=url):
                self.assertIs(namespace["request_post"](url, json={}), remote_post)
        self.assertEqual(len(calls), 4)

    def test_malformed_local_url_is_not_intercepted(self):
        namespace, calls, _, remote_post = self._transport()
        result = namespace["request_post"]("http://localhost:invalid/api/chat", json={})
        self.assertIs(result, remote_post)
        self.assertEqual(len(calls), 1)

    def test_local_tags_get_uses_local_adapter(self):
        namespace, calls, _, _ = self._transport()
        response = namespace["request_get"]("http://127.0.0.1:11434/api/tags")
        self.assertEqual(response.json()["models"][0]["name"], "qwen2.5:0.5b")
        self.assertEqual(calls, [])

    def test_remote_post_is_forwarded_without_interception(self):
        namespace, calls, _, remote_post = self._transport()
        result = namespace["request_post"]("https://example.com", json={"x": 1})
        self.assertIs(result, remote_post)
        self.assertEqual(calls[0][0], "post")

    def test_local_chat_post_uses_local_adapter(self):
        namespace, calls, _, _ = self._transport()
        response = namespace["request_post"](
            "http://127.0.0.1:11434/api/chat",
            json={"messages": [{"role": "user", "content": "hi"}], "stream": False},
        )
        self.assertEqual(response.json()["message"]["content"], "local chat")
        self.assertEqual(calls, [])

    def test_local_llm_does_not_patch_global_requests_methods(self):
        self.assertEqual(_attribute_assignments(LOCAL_TREE), [])

    def test_local_llm_has_explicit_transport_functions(self):
        names = {
            node.name for node in LOCAL_TREE.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        self.assertIn("request_get", names)
        self.assertIn("request_post", names)
        self.assertNotIn("install_hook", names)

    def test_brain_routes_only_ollama_calls_through_local_adapter(self):
        calls = [
            node for node in ast.walk(BRAIN_TREE)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        ]
        local_get = any(
            node.func.attr == "request_get"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "local_llm"
            for node in calls
        )
        local_post = any(
            node.func.attr == "request_post"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "local_llm"
            for node in calls
        )
        # The bundled local model is fixed, so no /api/tags network probe is needed.
        self.assertFalse(local_get)
        self.assertTrue(local_post)
        self.assertFalse(any(
            isinstance(node.func.value, ast.Name)
            and node.func.value.id == "local_llm"
            and node.func.attr == "install_hook"
            for node in calls
        ))


if __name__ == "__main__":
    unittest.main()
