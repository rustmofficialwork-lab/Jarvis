import unittest
from types import SimpleNamespace

import screen_writer


class ScreenWriteCommandTests(unittest.TestCase):
    def test_explicit_english_and_hinglish_commands(self):
        examples = {
            "Jarvis, type Hello world": "Hello world",
            "write this: Please call me": "Please call me",
            "Jarvis likho namaste": "namaste",
            "ye likho: Meeting at five": "Meeting at five",
            "isko type karo: Dhanyavaad": "Dhanyavaad",
        }
        for command, expected in examples.items():
            with self.subTest(command=command):
                self.assertEqual(screen_writer.parse_screen_write_command(command), expected)

    def test_normal_writing_requests_are_not_treated_as_typing(self):
        for command in (
            "write me an essay about space",
            "write a poem",
            "screen padho",
            "explain this",
            "type",
        ):
            with self.subTest(command=command):
                self.assertIsNone(screen_writer.parse_screen_write_command(command))

    def test_text_length_is_bounded(self):
        self.assertIsNone(screen_writer.parse_screen_write_command("type " + "x" * 1201))

    def test_only_writable_non_password_text_controls_are_allowed(self):
        safe = SimpleNamespace(
            ControlTypeName="EditControl", IsPassword=False, IsEnabled=True,
            GetValuePattern=lambda: SimpleNamespace(IsReadOnly=False),
            IsKeyboardFocusable=True, SetFocus=lambda: True,
        )
        self.assertTrue(screen_writer._is_safe_edit_control(safe))
        password = SimpleNamespace(
            ControlTypeName="EditControl", IsPassword=True, IsEnabled=True,
            GetValuePattern=lambda: SimpleNamespace(IsReadOnly=False),
            IsKeyboardFocusable=True, SetFocus=lambda: True,
        )
        readonly = SimpleNamespace(
            ControlTypeName="EditControl", IsPassword=False, IsEnabled=True,
            GetValuePattern=lambda: SimpleNamespace(IsReadOnly=True),
            IsKeyboardFocusable=True, SetFocus=lambda: True,
        )
        self.assertFalse(screen_writer._is_safe_edit_control(password))
        self.assertFalse(screen_writer._is_safe_edit_control(readonly))

    def test_win32_input_union_has_mouse_input_sized_layout(self):
        import ctypes
        self.assertEqual(ctypes.sizeof(screen_writer._INPUT_UNION), ctypes.sizeof(screen_writer._MOUSEINPUT))


if __name__ == "__main__":
    unittest.main()
