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
        calls = [
            node.func.id for node in ast.walk(run)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        ]
        self.assertLess(calls.index("try_instant_reflex"), calls.index("is_online"))

    def test_whisper_keeps_fast_decode_settings(self):
        call = next(
            node for node in ast.walk(TREE)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "transcribe"
        )
        kwargs = {kw.arg: ast.literal_eval(kw.value) for kw in call.keywords}
        self.assertEqual(kwargs["beam_size"], 1)
        self.assertEqual(kwargs["best_of"], 1)
        self.assertFalse(kwargs["vad_filter"])


if __name__ == "__main__":
    unittest.main()
