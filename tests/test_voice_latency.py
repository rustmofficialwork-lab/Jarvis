import ast
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "main.py").read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)


class VoiceLatencyTests(unittest.TestCase):
    def test_end_of_speech_tail_is_short(self):
        value = next(
            node.value for node in TREE.body
            if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == "END_SPEECH_SILENCE_SEC"
                    for target in node.targets)
        )
        self.assertAlmostEqual(ast.literal_eval(value), 0.65)

    def test_instant_reflex_runs_before_network_probe(self):
        worker = next(
            node for node in TREE.body
            if isinstance(node, ast.ClassDef) and node.name == "BrainWorker"
        )
        run = next(
            node for node in worker.body
            if isinstance(node, ast.FunctionDef) and node.name == "run"
        )
        calls = sorted(
            (node.lineno, node.func.id)
            for node in ast.walk(run)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        )
        names = [name for _, name in calls]
        self.assertIn("run_reflex_route", names)
        self.assertLess(names.index("run_reflex_route"), names.index("is_online"))

    def test_whisper_keeps_fast_decode_settings(self):
        call = next(
            node for node in ast.walk(TREE)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "transcribe"
        )
        kwargs = {kw.arg: kw.value for kw in call.keywords}
        self.assertEqual(ast.literal_eval(kwargs["beam_size"]), 1)
        self.assertEqual(ast.literal_eval(kwargs["best_of"]), 1)
        self.assertFalse(ast.literal_eval(kwargs["vad_filter"]))


if __name__ == "__main__":
    unittest.main()
