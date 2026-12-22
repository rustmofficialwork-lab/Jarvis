import ast
import unittest
from pathlib import Path


SOURCE = (Path(__file__).resolve().parents[1] / "main.py").read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)


class FloatingOrbTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.orb = next(
            node for node in TREE.body
            if isinstance(node, ast.ClassDef) and node.name == "JarvisOrb"
        )
        cls.methods = {
            node.name: node for node in cls.orb.body
            if isinstance(node, ast.FunctionDef)
        }

    def test_left_click_uses_single_toggle(self):
        self.assertIn("toggle_listening", self.methods)
        release = ast.get_source_segment(SOURCE, self.methods["mouseReleaseEvent"])
        self.assertIn("self.toggle_listening()", release)

    def test_second_click_stops_active_recording(self):
        toggle = ast.get_source_segment(SOURCE, self.methods["toggle_listening"])
        self.assertIn("if self.is_recording:", toggle)
        self.assertIn("self.stop_listening_and_process()", toggle)

    def test_thinking_and_speaking_click_interrupts_current_turn(self):
        toggle = ast.get_source_segment(SOURCE, self.methods["toggle_listening"])
        self.assertIn('("thinking", "speaking", "alert")', toggle)
        self.assertIn("self.abort_speech_event.set()", toggle)

    def test_clean_glass_orb_uses_audio_reactive_voice_bars(self):
        paint = ast.get_source_segment(SOURCE, self.methods["paintEvent"])
        self.assertIn("Deep-blue glass body", paint)
        self.assertIn("if listening:", paint)
        self.assertIn("level * (8.0", paint)
        self.assertIn("bar_width = 3.8", paint)
        self.assertNotIn("Fine holographic orbital tracks", paint)


if __name__ == "__main__":
    unittest.main()
