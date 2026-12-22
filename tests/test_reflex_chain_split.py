import ast
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "brain.py").read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)
FUNCTION = next(node for node in TREE.body if isinstance(node, ast.FunctionDef)
                and node.name == "_split_reflex_steps")
MODULE = ast.Module(body=[FUNCTION], type_ignores=[])


class ReflexChainSplitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        namespace = {"re": re}
        exec(compile(MODULE, str(ROOT / "brain.py"), "exec"), namespace)
        cls.split_steps = staticmethod(namespace["_split_reflex_steps"])

    def test_english_and_then_stays_one_separator(self):
        self.assertEqual(
            self.split_steps("open chrome and then type hello in notepad"),
            ["open chrome", "type hello in notepad"],
        )

    def test_hinglish_aur_phir_stays_one_separator(self):
        self.assertEqual(
            self.split_steps("calculator kholo aur phir volume badhao"),
            ["calculator kholo", "volume badhao"],
        )

    def test_simple_conjunctions_still_split(self):
        self.assertEqual(
            self.split_steps("open calculator and open notepad"),
            ["open calculator", "open notepad"],
        )


if __name__ == "__main__":
    unittest.main()
