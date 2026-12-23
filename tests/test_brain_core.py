import ast
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "brain.py").read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)


def load_reasoning_engine(model_call):
    node = next(
        item for item in TREE.body
        if isinstance(item, ast.ClassDef) and item.name == "JarvisReasoningEngine"
    )
    module = ast.Module(body=[node], type_ignores=[])
    namespace = {"_ask_gemma_base": model_call}
    exec(compile(module, str(ROOT / "brain.py"), "exec"), namespace)
    return namespace["JarvisReasoningEngine"]()


class BrainArchitectureTests(unittest.TestCase):
    def test_public_entry_point_uses_one_core(self):
        core = next(
            node for node in TREE.body
            if isinstance(node, ast.ClassDef) and node.name == "JarvisBrainCore"
        )
        public = next(
            node for node in TREE.body
            if isinstance(node, ast.FunctionDef) and node.name == "ask_gemma"
        )
        self.assertTrue(any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "respond"
            for node in ast.walk(public)
        ))
        self.assertIn("_BRAIN_CORE", ast.get_source_segment(SOURCE, public))
        self.assertIn("def respond", ast.get_source_segment(SOURCE, core))

    def test_council_uses_architect_pragmatist_and_synthesis_passes(self):
        calls = []
        def fake(prompt):
            calls.append(prompt)
            return {"reply": f"pass-{len(calls)}"}
        result = load_reasoning_engine(fake).council("Build a safe test")
        self.assertEqual(len(calls), 3)
        self.assertIn("pass-3", result)
        self.assertIn("systems architect", calls[0])
        self.assertIn("pragmatic engineer", calls[1])
        self.assertIn("Synthesize", calls[2])

    def test_critic_reviews_draft_and_falls_back_if_review_empty(self):
        calls = []
        def fake(prompt):
            calls.append(prompt)
            return {"reply": "Draft answer"} if len(calls) == 1 else {"reply": ""}
        result = load_reasoning_engine(fake).critique("Explain the task")
        self.assertEqual(len(calls), 2)
        self.assertEqual(result, "Draft answer")
        self.assertIn("Review this answer", calls[1])

    def test_swarm_is_bounded_to_three_specialists_and_one_synthesis(self):
        calls = []
        def fake(prompt):
            calls.append(prompt)
            return {"reply": f"review-{len(calls)}"}
        result = load_reasoning_engine(fake).swarm("Design a reliable app")
        self.assertEqual(len(calls), 4)
        self.assertIn("review-4", result)
        self.assertIn("Security reviewer", calls[1])
        self.assertIn("Test engineer", calls[2])

    def test_legacy_java_brain_engines_are_removed(self):
        self.assertFalse((ROOT / "advanced" / "JarvisBrain.java").exists())
        self.assertFalse((ROOT / "advanced" / "JarvisUnifiedBrain.java").exists())
        self.assertFalse((ROOT / "Run_Advanced_JARVIS.bat").exists())
        self.assertFalse((ROOT / "Run_Unified_JARVIS.bat").exists())


if __name__ == "__main__":
    unittest.main()
