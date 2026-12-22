import ast
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "brain.py").read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)
FUNCTION = next(
    node for node in TREE.body
    if isinstance(node, ast.FunctionDef) and node.name == "_wants_live_data"
)
MODULE = ast.Module(body=[FUNCTION], type_ignores=[])


class LiveDataTriggerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        namespace = {"re": re}
        exec(compile(MODULE, str(ROOT / "brain.py"), "exec"), namespace)
        cls.detect = staticmethod(namespace["_wants_live_data"])

    def test_english_freshness_requests_are_detected(self):
        for phrase in ("latest AI news", "weather today", "current price", "what is happening right now"):
            with self.subTest(phrase=phrase):
                self.assertTrue(self.detect(phrase))

    def test_hindi_and_hinglish_freshness_requests_are_detected(self):
        for phrase in ("aaj ka mausam", "abhi ka stock rate", "taaza news", "live score"):
            with self.subTest(phrase=phrase):
                self.assertTrue(self.detect(phrase))

    def test_general_questions_do_not_force_live_search(self):
        for phrase in ("explain photosynthesis", "open calculator", "what is a variable"):
            with self.subTest(phrase=phrase):
                self.assertFalse(self.detect(phrase))

    def test_direct_voice_search_uses_live_result_retrieval(self):
        reflex = next(
            node for node in TREE.body
            if isinstance(node, ast.FunctionDef) and node.name == "_try_single_reflex"
        )
        router = next(
            node for node in TREE.body
            if isinstance(node, ast.FunctionDef) and node.name == "_v2_route"
        )
        reflex_source = ast.get_source_segment(SOURCE, reflex) or ""
        router_source = ast.get_source_segment(SOURCE, router) or ""
        self.assertIn("_perform_live_web_search(query, open_browser=True)", reflex_source)
        self.assertGreaterEqual(router_source.count("_perform_live_web_search(q, open_browser=True)"), 2)

    def test_live_results_prompt_uses_real_newlines(self):
        tree = ast.parse(SOURCE)
        stream_fn = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "stream_gemma_sentences"
        )
        constants = [
            node.value for node in ast.walk(stream_fn)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        ]
        live_prompt = next(value for value in constants if "LIVE WEB RESULTS" in value)
        self.assertTrue(live_prompt.startswith("\n\n"))


if __name__ == "__main__":
    unittest.main()
