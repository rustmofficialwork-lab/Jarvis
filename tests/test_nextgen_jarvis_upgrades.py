"""Automated verification tests for all 6 Next-Gen Marvel JARVIS upgrades."""
from __future__ import annotations

import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from core.browser_agent import BrowserCoPilot, is_sensitive_browser_target, validate_browser_url
from core.realtime_voice import RealtimeVoiceController, VoiceConfig
from core.reflex import ReflexEngine
from core.routines import CustomRoutineStore, parse_routine_creation_command
from core.vision_click import match_ocr_target, parse_ocr_boxes, vision_locate_target
from core.window_manager import compute_snap_rect
from main import JarvisApp
from skills import browser_skill, comms_skill, files_skill


class TestNextGenMarvelJarvis(unittest.TestCase):
    def test_1_hybrid_stt_and_instant_barge_in_event(self):
        stopped = []
        ctrl = RealtimeVoiceController(
            command_handler=lambda c: c,
            tts_speak=lambda _t: None,
            tts_stop=lambda: stopped.append(True),
            tts_is_speaking=lambda: True,
            config=VoiceConfig(
                enabled=False,
                allow_online_stt=True,
                groq_api_key="gsk_test_dummy",
                barge_in_enabled=True,
            ),
        )
        pcm = np.zeros(1600, dtype=np.int16)
        with patch.object(ctrl, "_transcribe_groq_whisper", return_value="hey jarvis time batao") as mock_groq:
            out = ctrl._transcribe(pcm)
        self.assertEqual(out, "hey jarvis time batao")
        mock_groq.assert_called_once()

        # Stop command immediately sets barge-in cancellation event and calls tts_stop
        ctrl._barge_in_event.clear()
        ctrl._follow_up_until = 999999999.0
        ctrl._accept_transcript("ruko", 0.0)
        self.assertTrue(ctrl._barge_in_event.is_set())
        self.assertTrue(stopped)

    def test_2_offline_ocr_matching_and_vision_grid_locator(self):
        raw = '[{"text":"Search","x":100,"y":200,"w":80,"h":30},{"text":"Send Message","x":500,"y":700,"w":120,"h":40}]'
        boxes = parse_ocr_boxes(raw)
        self.assertEqual(len(boxes), 2)
        hit = match_ocr_target(boxes, "send message")
        self.assertIsNotNone(hit)
        self.assertEqual((hit["x"], hit["y"]), (560, 720))

        # Vision LLM fallback returns coordinates cleanly when OCR misses
        with tempfile.TemporaryDirectory() as td:
            img = Path(td) / "screen.png"
            from PIL import Image
            Image.new("RGB", (800, 600), (10, 20, 30)).save(img, "PNG")
            fake_llm = SimpleNamespace(
                analyze_image=lambda _p, _prompt: SimpleNamespace(
                    provider="gemini", text='{"found": true, "x": 320, "y": 240, "label": "Play Icon"}'
                )
            )
            with patch("core.vision_click.ocr_locate_text_windows", return_value=None):
                res = vision_locate_target("Play Icon", llm=fake_llm, image_path=img)
            self.assertTrue(res["ok"])
            self.assertEqual((res["x"], res["y"]), (320, 240))
            self.assertTrue(str(res["method"]).startswith("vision-grid"))

    def test_3_browser_copilot_safety_and_price_compare(self):
        ok1, u1 = validate_browser_url("example.com")
        self.assertTrue(ok1)
        self.assertEqual(u1, "https://example.com")
        self.assertFalse(validate_browser_url("http://127.0.0.1:8765")[0])
        self.assertFalse(validate_browser_url("file:///etc/passwd")[0])
        self.assertTrue(is_sensitive_browser_target("Place Order & Pay"))
        self.assertFalse(is_sensitive_browser_target("Next Page"))

        with tempfile.TemporaryDirectory() as td:
            bp = BrowserCoPilot(Path(td) / "profile", headless=True)
            res = bp.click("Buy Now", confirmed=False)
            self.assertTrue(res["ok"])
            self.assertTrue(res["needs_confirmation"])
            self.assertIn("Haan", str(res["output"]))

        with patch(
            "skills.web_skill.search_web",
            return_value={
                "ok": True,
                "results": [{"title": "Sony WH-1000XM5", "snippet": "Available at Rs 26,990 on Amazon India"}],
            },
        ):
            cmp_res = browser_skill.compare_prices("Sony XM5")
            self.assertTrue(cmp_res["ok"])
            self.assertIn("26,990", str(cmp_res["output"]))

    def test_4_comms_hub_whatsapp_and_email_voice_confirmation_gate(self):
        # Reflex parsing
        rx = ReflexEngine()
        m_wa = rx.match("Rahul ko WhatsApp par message bhejo ki 10 min me call karta hoon")
        self.assertIsNotNone(m_wa)
        self.assertEqual((m_wa.skill, m_wa.action), ("comms_skill", "send_whatsapp"))
        self.assertEqual(m_wa.params["recipient"], "Rahul")
        self.assertIn("10 min", str(m_wa.params["message"]))

        m_em = rx.match("mere unread emails batao")
        self.assertIsNotNone(m_em)
        self.assertEqual((m_em.skill, m_em.action), ("comms_skill", "read_unread_emails"))

        # WhatsApp & Email MUST ask for voice "Haan" confirmation before sending
        wa_gate = comms_skill.send_whatsapp("9876543210", "Hello Boss", confirmed=False)
        self.assertTrue(wa_gate["ok"])
        self.assertTrue(wa_gate["needs_confirmation"])
        self.assertIn("Haan", str(wa_gate["output"]))

        em_gate = comms_skill.send_email("boss@example.com", "Update", "Project ready", confirmed=False)
        self.assertTrue(em_gate["ok"])
        self.assertTrue(em_gate["needs_confirmation"])
        self.assertIn("Haan", str(em_gate["output"]))

        # End-to-end through Brain: WhatsApp reflex pauses -> "Haan" executes!
        with tempfile.TemporaryDirectory() as td:
            skills_dst = Path(td) / "skills"
            skills_dst.mkdir(parents=True, exist_ok=True)
            (skills_dst / "comms_skill.py").write_text(
                Path("skills/comms_skill.py").read_text(encoding="utf-8"), encoding="utf-8"
            )
            app = JarvisApp(base_dir=Path(td), headless=True)
            try:
                r1 = app.handle_command("9876543210 ko WhatsApp par message bhejo ki meeting ready hai")
                self.assertIn("Haan", r1)
                self.assertIsNotNone(app.brain._pending_confirmation)
                with patch("webbrowser.open", return_value=True) as mock_open:
                    r2 = app.handle_command("Haan")
                self.assertIn("Confirmed step complete", r2)
                self.assertTrue(mock_open.called)
                self.assertIsNone(app.brain._pending_confirmation)
            finally:
                app.shutdown()

    def test_5_window_manager_document_brain_and_smart_organizer(self):
        # Split-screen geometry math
        self.assertEqual(compute_snap_rect("left", (0, 0, 1920, 1040)), (0, 0, 960, 1040))
        self.assertEqual(compute_snap_rect("right", (0, 0, 1920, 1040)), (960, 0, 960, 1040))

        rx = ReflexEngine()
        ms = rx.match("VS Code left me aur Chrome right me lagao")
        self.assertIsNotNone(ms)
        self.assertEqual((ms.skill, ms.action), ("system_skill", "arrange_split_screen"))

        mf = rx.match("Spotify ko focus karo")
        self.assertIsNotNone(mf)
        self.assertEqual((mf.skill, mf.action), ("system_skill", "focus_window"))

        mo = rx.match("Downloads folder smart organize karo")
        self.assertIsNotNone(mo)
        self.assertEqual((mo.skill, mo.action), ("files_skill", "smart_organize_folder"))

        # Real DOCX extraction (stdlib XML) + Smart Category Organizer with Time-Machine backup
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            docx_path = root / "brief.docx"
            with zipfile.ZipFile(docx_path, "w") as zf:
                zf.writestr(
                    "word/document.xml",
                    '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                    "<w:body><w:p><w:r><w:t>JARVIS Quantum Launch Plan Ready</w:t></w:r></w:p></w:body></w:document>",
                )
            ext_res = files_skill.extract_document_text(str(docx_path))
            self.assertTrue(ext_res["ok"])
            self.assertIn("Quantum Launch Plan", str(ext_res["text"]))

            sum_res = files_skill.summarize_document(str(docx_path))
            self.assertTrue(sum_res["ok"])
            self.assertIn("Quantum Launch Plan", str(sum_res["output"]))

            dl = root / "messy_downloads"
            dl.mkdir()
            (dl / "photo.png").write_bytes(b"img")
            (dl / "invoice.pdf").write_bytes(b"%PDF-1.4")
            (dl / "clip.mp4").write_bytes(b"vid")
            from core.time_machine import TimeMachine
            tm = TimeMachine(root / "snaps")
            org = files_skill.smart_organize_folder(str(dl), context={"time_machine": tm})
            self.assertTrue(org["ok"])
            self.assertEqual(org["moved"], 3)
            self.assertTrue((dl / "Images" / "photo.png").exists())
            self.assertTrue((dl / "PDFs" / "invoice.pdf").exists())
            self.assertTrue((dl / "Videos" / "clip.mp4").exists())

    def test_6_voice_created_custom_routines_and_dashboard_controls(self):
        parsed = parse_routine_creation_command(
            "Jab main 'Trading Mode' bolu toh time batao aur date batao"
        )
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed[0].lower(), "trading mode")
        self.assertEqual(len(parsed[1]), 2)

        env_backup = dict(os.environ)
        with tempfile.TemporaryDirectory() as td:
            skills_dst = Path(td) / "skills"
            skills_dst.mkdir(parents=True, exist_ok=True)
            (skills_dst / "system_skill.py").write_text(
                Path("skills/system_skill.py").read_text(encoding="utf-8"), encoding="utf-8"
            )
            app = JarvisApp(base_dir=Path(td), headless=True)
            try:
                # Safety guard blocks saving destructive routine step
                bad = app.routines.save_routine("bad mode", ["rm -rf /"])
                self.assertFalse(bad["ok"])

                # Voice creation + execution end-to-end
                r_save = app.handle_command("Jab main 'Trading Mode' bolu toh time batao aur date batao")
                self.assertIn("Trading Mode", r_save)
                self.assertIn("save", r_save.lower())

                r_run = app.handle_command("Trading Mode")
                self.assertIn("Routine 'Trading Mode' complete", r_run)
                self.assertIn("Abhi time hai", r_run)

                # Dashboard HTML includes Hybrid Fast STT, Custom Voice Routines, and Email Hub
                html_page = app.dashboard._render_html()
                self.assertIn("Hybrid Fast STT (Groq)", html_page)
                self.assertIn("Custom Voice Routines", html_page)
                self.assertIn("Trading Mode", html_page)
                self.assertIn("Email Hub (IMAP / SMTP)", html_page)

                # Save email config securely (encrypted) & delete routine
                sv = app._dashboard_save_settings({
                    "prefs": {"email_address": "boss@example.com", "voice_allow_online_stt": True},
                    "keys": {"email_app_password": "abcd efgh ijkl mnop"},
                })
                self.assertTrue(sv["ok"])
                self.assertTrue(sv["settings"]["email_configured"])
                self.assertTrue(app.config.voice_allow_online_stt)

                rid = app.routines.list_routines()[0]["id"]
                del_res = app._dashboard_delete_routine(rid)
                self.assertTrue(del_res["ok"])
                self.assertEqual(len(app.routines.list_routines()), 0)
            finally:
                app.shutdown()
                os.environ.clear()
                os.environ.update(env_backup)


if __name__ == "__main__":
    unittest.main()
