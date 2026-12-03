import unittest
from types import SimpleNamespace
from unittest.mock import patch
import screen_reader

from screen_reader import (
    ScreenContent, build_screen_history_entries, build_screen_read_prompt, build_screen_explanation_prompt,
    is_screen_read_command, is_screen_explanation_followup, read_active_screen,
    screen_context_is_fresh,
)


class ScreenReadCommandTests(unittest.TestCase):
    def test_explicit_hinglish_and_english_phrases_are_recognized(self):
        for phrase in (
            "Jarvis, screen par kya likha hai?",
            "read my screen",
            "screen padho",
            "what is on my screen",
            "current screen read karo",
            "Jarvis screen pe kya hai",
            "Jarvis screen ko padh ke samjhao",
        ):
            self.assertTrue(is_screen_read_command(phrase), phrase)

    def test_unrelated_requests_are_not_captured(self):
        self.assertFalse(is_screen_read_command("screen brightness badhao"))
        self.assertFalse(is_screen_read_command("read my documents"))


class ScreenReaderTests(unittest.TestCase):
    def test_reads_foreground_window_and_visible_control_text(self):
        child = SimpleNamespace(
            Name="Save changes", ControlTypeName="TextControl",
            IsOffscreen=False, IsPassword=False, GetChildren=lambda: [],
        )
        root = SimpleNamespace(
            Name="Notepad", ControlTypeName="Window",
            IsOffscreen=False, IsPassword=False, GetChildren=lambda: [child],
        )
        result = read_active_screen(SimpleNamespace(GetForegroundControl=lambda: root))
        self.assertEqual(result.window_title, "Notepad")
        self.assertIn("Notepad", result.text)
        self.assertIn("Save changes", result.text)
        self.assertEqual(result.controls_read, 2)

    def test_password_controls_are_redacted_before_ocr(self):
        secret = SimpleNamespace(
            Name="my-secret-value", ControlTypeName="EditControl",
            BoundingRectangle=(100, 100, 300, 140),
            IsOffscreen=False, IsPassword=True, GetChildren=lambda: [],
        )
        root = SimpleNamespace(
            Name="Sign in", ControlTypeName="Window",
            IsOffscreen=False, IsPassword=False, GetChildren=lambda: [secret],
        )
        uia = SimpleNamespace(GetForegroundControl=lambda: root)
        with patch.object(screen_reader, "capture_foreground_window_image", return_value=object()) as capture:
            with patch.object(screen_reader, "run_local_ocr", return_value="Sign in") as ocr:
                result = read_active_screen(uia)
        self.assertIn("Sign in", result.text)
        self.assertNotIn("my-secret-value", result.text)
        self.assertEqual(capture.call_args.kwargs["redactions"], [(100, 100, 300, 140)])
        ocr.assert_called_once()

    def test_edit_field_values_are_not_read_even_when_not_password_marked(self):
        secret = SimpleNamespace(Value="typed private search",)
        edit = SimpleNamespace(
            Name="Search", ControlTypeName="EditControl",
            BoundingRectangle=(10, 10, 250, 40),
            IsOffscreen=False, IsPassword=False,
            GetValuePattern=lambda: secret,
            GetTextPattern=lambda: secret,
            GetChildren=lambda: [],
        )
        root = SimpleNamespace(
            Name="Browser", ControlTypeName="Window",
            IsOffscreen=False, IsPassword=False, GetChildren=lambda: [edit],
        )
        with patch.object(screen_reader, "capture_foreground_window_image", return_value=object()):
            with patch.object(screen_reader, "run_local_ocr", return_value="page image words"):
                result = read_active_screen(SimpleNamespace(GetForegroundControl=lambda: root))
        self.assertIn("Search", result.text)
        self.assertIn("page image words", result.text)
        self.assertNotIn("typed private search", result.text)

    def test_offscreen_controls_are_skipped(self):
        hidden = SimpleNamespace(
            Name="Hidden text", ControlTypeName="Text",
            IsOffscreen=True, IsPassword=False, GetChildren=lambda: [],
        )
        root = SimpleNamespace(
            Name="Editor", ControlTypeName="Window",
            IsOffscreen=False, IsPassword=False, GetChildren=lambda: [hidden],
        )
        with patch.object(screen_reader, "capture_foreground_window_image", return_value=object()):
            with patch.object(screen_reader, "run_local_ocr", return_value="visible image text"):
                result = read_active_screen(SimpleNamespace(GetForegroundControl=lambda: root))
        self.assertNotIn("Hidden text", result.text)
        self.assertEqual(result.text, "visible image text")

    def test_empty_accessibility_tree_reports_limitation(self):
        root = SimpleNamespace(
            Name="", ControlTypeName="Window",
            IsOffscreen=False, IsPassword=False, GetChildren=lambda: [],
        )
        with patch.object(screen_reader, "capture_foreground_window_image", return_value=object()):
            with patch.object(screen_reader, "run_local_ocr", return_value=""):
                with self.assertRaisesRegex(RuntimeError, "local OCR found no readable text"):
                    read_active_screen(SimpleNamespace(GetForegroundControl=lambda: root))


    def test_ocr_fallback_reads_image_text_when_accessibility_tree_is_empty(self):
        root = SimpleNamespace(
            Name="Image Viewer", ControlTypeName="Window",
            NativeWindowHandle=123, IsOffscreen=False, IsPassword=False,
            GetChildren=lambda: [],
        )
        with patch.object(screen_reader, "capture_foreground_window_image", return_value=object()) as capture:
            with patch.object(screen_reader, "run_local_ocr", return_value="Text inside image") as ocr:
                result = read_active_screen(SimpleNamespace(GetForegroundControl=lambda: root))
        self.assertEqual(result.window_title, "Image Viewer")
        self.assertEqual(result.text, "Text inside image")
        capture.assert_called_once()
        ocr.assert_called_once()

    def test_ocr_is_skipped_when_password_or_edit_controls_are_present(self):
        edit = SimpleNamespace(
            Name="", ControlTypeName="EditControl", IsOffscreen=False,
            IsPassword=False, GetChildren=lambda: [],
        )
        root = SimpleNamespace(
            Name="Sign in", ControlTypeName="Window", IsOffscreen=False,
            IsPassword=False, GetChildren=lambda: [edit],
        )
        with patch.object(screen_reader, "capture_foreground_window_image") as capture:
            with self.assertRaisesRegex(RuntimeError, "OCR was skipped"):
                read_active_screen(SimpleNamespace(GetForegroundControl=lambda: root))
        capture.assert_not_called()

    def test_rapidocr_output_is_deduplicated_and_bounded(self):
        fake_engine = lambda image: SimpleNamespace(txts=("Hello", "Hello", "World"))
        self.assertEqual(screen_reader.run_local_ocr(object(), engine=fake_engine), "Hello\nWorld")

    def test_screen_history_saves_metadata_not_extracted_text_or_explanation(self):
        screen = ScreenContent("Private Browser Tab", "private page text", 4)
        entries = build_screen_history_entries(
            "screen padho", screen, "explanation"
        )
        serialized = repr(entries)
        self.assertNotIn("Private Browser Tab", serialized)
        self.assertIn("were not saved to chat history", serialized)
        self.assertNotIn("private page text", serialized)

    def test_prompt_marks_screen_text_as_untrusted_and_discloses_local_ocr_capture(self):
        prompt = build_screen_read_prompt(ScreenContent("Browser", "page content", 3))
        self.assertIn("untrusted data", prompt)
        self.assertIn("foreground-window screenshot was processed in memory only", prompt)
        self.assertIn("was not saved or uploaded", prompt)
        self.assertIn("no camera feed was captured", prompt)
        self.assertNotIn("no screenshot or camera feed was captured", prompt)
        self.assertIn("page content", prompt)
        self.assertIn("Browser", prompt)


class ScreenExplanationTests(unittest.TestCase):
    def test_hindi_and_english_followups_are_detected(self):
        for phrase in ("Hindi mein samjhao", "mujhe samajh nahi aaya", "explain this", "Explain in English"):
            self.assertTrue(is_screen_explanation_followup(phrase), phrase)

    def test_unrelated_prompt_is_not_a_screen_followup(self):
        self.assertFalse(is_screen_explanation_followup("Chrome kholo"))
        self.assertFalse(is_screen_explanation_followup("Explain quantum physics"))
        self.assertFalse(is_screen_explanation_followup("Physics samjhao"))

    def test_screen_referential_followups_are_recognized(self):
        for phrase in (
            "Jarvis, ye samjhao",
            "iska matlab kya hai",
            "Explain this in English",
            "Hindi mein samjhao",
            "mujhe samajh nahi aaya",
        ):
            self.assertTrue(is_screen_explanation_followup(phrase), phrase)

    def test_screen_context_expires_after_ten_minutes(self):
        self.assertTrue(screen_context_is_fresh(100.0, now=200.0))
        self.assertFalse(screen_context_is_fresh(100.0, now=701.0))
        self.assertFalse(screen_context_is_fresh(None, now=101.0))
        self.assertFalse(screen_context_is_fresh(200.0, now=100.0))

    def test_explanation_prompt_uses_requested_language_and_teaching_style(self):
        screen = ScreenContent("Browser", "A CPU executes instructions.", 2)
        hindi = build_screen_explanation_prompt(screen, "Hindi mein samjhao")
        english = build_screen_explanation_prompt(screen, "Explain this in English")
        self.assertIn("simple Hindi", hindi)
        self.assertIn("English", english)
        self.assertIn("give a small relevant example", hindi)
        self.assertIn("A CPU executes instructions.", english)
        wake_english = build_screen_explanation_prompt(screen, "Jarvis, explain this in English")
        wake_hindi = build_screen_explanation_prompt(screen, "Jarvis, Hindi mein samjhao")
        self.assertIn("in English", wake_english)
        self.assertIn("simple Hindi", wake_hindi)
        mixed = build_screen_explanation_prompt(
            screen, "Hindi mein samjhao, English word ka matlab bhi batao"
        )
        self.assertIn("simple Hindi", mixed)
        self.assertLessEqual(len(build_screen_read_prompt(
            ScreenContent("Browser", "x" * 12000, 3)
        )), 6000)


if __name__ == "__main__":
    unittest.main()
