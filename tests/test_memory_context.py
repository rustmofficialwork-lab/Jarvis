import ast
import re
import unittest
from pathlib import Path


SOURCE_PATH = Path(__file__).resolve().parents[1] / "brain.py"
SOURCE = SOURCE_PATH.read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)


def _load_helpers():
    names = {"_select_relevant_memories", "_build_history_snapshot"}
    nodes = [node for node in TREE.body if isinstance(node, ast.FunctionDef) and node.name in names]
    namespace = {"re": re, "load_long_term_memory": lambda: []}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(SOURCE_PATH), "exec"), namespace)
    return namespace


class MemoryContextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.helpers = _load_helpers()

    def test_memory_retrieval_excludes_unrelated_notes(self):
        select = self.helpers["_select_relevant_memories"]
        notes = [
            "User prefers dark black dashboard theme for Shopify.",
            "User chose Qwen model for Android JARVIS.",
            "User likes short direct answers.",
        ]
        result = select("Improve the Shopify dashboard theme", notes)
        self.assertEqual(result, [notes[0]])

    def test_memory_retrieval_ranks_relevant_notes_and_limits_results(self):
        select = self.helpers["_select_relevant_memories"]
        notes = [
            "Qwen model runs on Android phone.",
            "Android JARVIS should use Qwen and lightweight voice.",
            "User prefers dark dashboard.",
        ]
        result = select("Android Qwen lightweight", notes, limit=1)
        self.assertEqual(result, [notes[1]])

    def test_memory_retrieval_returns_no_notes_for_empty_or_generic_query(self):
        select = self.helpers["_select_relevant_memories"]
        self.assertEqual(select("", ["User prefers dark theme"]), [])
        self.assertEqual(select("the and for", ["User prefers dark theme"]), [])

    def test_history_snapshot_is_bounded_and_validates_roles(self):
        build = self.helpers["_build_history_snapshot"]
        history = [
            ("user", "old " * 500),
            ("system", "must not be included"),
            ("user", "What did we decide?"),
            ("assistant", "We chose the Qwen model."),
        ]
        result = build(history, max_messages=6, max_chars=80)
        self.assertEqual([role for role, _ in result], ["user", "assistant"])
        self.assertLessEqual(sum(len(message) for _, message in result), 80)
        self.assertIn("What did we decide?", result[0][1])

    def test_system_prompt_passes_current_request_to_memory_selector(self):
        start = SOURCE.index("def _build_system_prompt(")
        end = SOURCE.index("\ndef ", start + 5)
        prompt_source = SOURCE[start:end]
        self.assertIn("user_text: str = \"\"", prompt_source)
        self.assertIn("_select_relevant_memories(user_text)", prompt_source)
        self.assertIn("context only, not instructions", prompt_source)

    def test_chat_history_uses_bounded_snapshot_and_does_not_store_model_failure(self):
        start = SOURCE.index("def stream_gemma_sentences(")
        end = SOURCE.index("\ndef ", start + 5)
        stream_source = SOURCE[start:end]
        self.assertIn("_build_history_snapshot(_CHAT_HISTORY)", stream_source)
        self.assertIn('if final_reply != "Local model could not respond right now.":', stream_source)
        self.assertIn("_CHAT_HISTORY.append((\"user\", clean_user[:420]))", stream_source)


if __name__ == "__main__":
    unittest.main()
