"""Tests for v5.6.0: 10s follow-up listening, real spoken cues, and strict male voice guard."""
from __future__ import annotations

import time
import unittest

from config import ensure_male_tts_voice
from core.hud import FloatingHUD
from core.realtime_voice import RealtimeVoiceController, VoiceConfig


class TestV560VoiceFlow(unittest.TestCase):
    def test_strict_male_voice_guard(self) -> None:
        self.assertEqual(ensure_male_tts_voice("en-IN-NeerjaNeural"), "en-IN-PrabhatNeural")
        self.assertEqual(ensure_male_tts_voice("hi-IN-SwaraNeural"), "en-IN-PrabhatNeural")
        self.assertEqual(ensure_male_tts_voice("Microsoft Zira Desktop"), "en-IN-PrabhatNeural")
        self.assertEqual(ensure_male_tts_voice(""), "en-IN-PrabhatNeural")
        self.assertEqual(ensure_male_tts_voice("hi-IN-MadhurNeural"), "hi-IN-MadhurNeural")
        self.assertEqual(ensure_male_tts_voice("en-US-GuyNeural"), "en-US-GuyNeural")

    def test_voice_config_10s_followup_defaults(self) -> None:
        cfg = VoiceConfig()
        self.assertEqual(cfg.follow_up_window_sec, 10.0)
        self.assertEqual(cfg.silence_frames, 11)

    def test_command_loop_speaks_thinking_cue_and_opens_followup(self) -> None:
        spoken: list[str] = []
        statuses: list[str] = []

        def _slow_cmd(_text: str) -> str:
            time.sleep(0.9)
            return "Kaam ho gaya Boss."

        ctrl = RealtimeVoiceController(
            command_handler=_slow_cmd,
            tts_speak=lambda t: spoken.append(t),
            status_callback=lambda st, _d: statuses.append(st),
            config=VoiceConfig(enabled=False, follow_up_window_sec=10.0),
            cue_fn=lambda kind: "Ek second, check karta hoon." if kind == "thinking" else "Sun raha hoon Boss.",
        )
        ctrl._enabled.set()
        ctrl._stop.clear()
        ctrl._commands.put("weather batao")

        import threading
        t = threading.Thread(target=ctrl._command_loop, daemon=True)
        t.start()
        deadline = time.monotonic() + 3.0
        while len(spoken) < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
        ctrl._enabled.clear()
        ctrl._stop.set()
        t.join(timeout=1.5)

        self.assertIn("Ek second, check karta hoon.", spoken)
        self.assertIn("Kaam ho gaya Boss.", spoken)
        self.assertIn("processing", statuses)
        self.assertIn("listening_command", statuses)
        self.assertTrue(ctrl._in_follow_up_window())

    def test_hud_distinct_state_mapping(self) -> None:
        hud = FloatingHUD(enabled=False)
        hud.update_voice_status("disabled")
        self.assertEqual(hud.state, "IDLE")
        hud.update_voice_status("idle_wake_wait")
        self.assertEqual(hud.state, "IDLE")
        hud.update_voice_status("listening_command")
        self.assertEqual(hud.state, "LISTENING")
        hud.update_voice_status("processing")
        self.assertEqual(hud.state, "THINKING")


if __name__ == "__main__":
    unittest.main()
