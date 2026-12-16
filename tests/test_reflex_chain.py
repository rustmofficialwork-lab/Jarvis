import ast
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TREE = ast.parse((ROOT / "brain.py").read_text(encoding="utf-8"))
FUNCTION = next(
    node for node in TREE.body
    if isinstance(node, ast.FunctionDef) and node.name == "_run_reflex_chain"
)
MODULE = ast.Module(body=[FUNCTION], type_ignores=[])


class ReflexChainTests(unittest.TestCase):
    def test_partial_chain_is_reported_without_retry(self):
        calls = []

        def fake_step(text, is_chained_step=False):
            calls.append((text, is_chained_step))
            return "Opened Calculator." if text == "open calculator" else None

        namespace = {"_try_single_reflex": fake_step}
        exec(compile(MODULE, str(ROOT / "brain.py"), "exec"), namespace)
        result = namespace["_run_reflex_chain"](["open calculator", "unsupported step"])
        self.assertEqual(len(calls), 2)
        self.assertIn("Opened Calculator.", result["reply"])
        self.assertIn("did not retry the full command", result["reply"])

    def test_fully_handled_chain_runs_each_step_once(self):
        calls = []

        def fake_step(text, is_chained_step=False):
            calls.append(text)
            return f"Handled {text}."

        namespace = {"_try_single_reflex": fake_step}
        exec(compile(MODULE, str(ROOT / "brain.py"), "exec"), namespace)
        result = namespace["_run_reflex_chain"](["step one", "step two"])
        self.assertEqual(calls, ["step one", "step two"])
        self.assertIn("Handled step one.", result["reply"])
        self.assertIn("Handled step two.", result["reply"])

    def test_unrecognized_first_step_falls_back_cleanly(self):
        namespace = {"_try_single_reflex": lambda *args, **kwargs: None}
        exec(compile(MODULE, str(ROOT / "brain.py"), "exec"), namespace)
        self.assertIsNone(namespace["_run_reflex_chain"](["unknown", "open calculator"]))


if __name__ == "__main__":
    unittest.main()
