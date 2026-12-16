import ast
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


class LocalLLMHttpIsolationTests(unittest.TestCase):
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
        self.assertTrue(local_get)
        self.assertTrue(local_post)
        self.assertFalse(any(
            isinstance(node.func.value, ast.Name)
            and node.func.value.id == "local_llm"
            and node.func.attr == "install_hook"
            for node in calls
        ))


if __name__ == "__main__":
    unittest.main()
