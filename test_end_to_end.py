from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from main import JarvisApp


class TestJarvisEndToEnd(unittest.TestCase):
    def test_full_orchestrator_offline(self):
        with tempfile.TemporaryDirectory() as td:
            sandbox_root = Path(td) / "jarvis"
            shutil.copytree(ROOT / "skills", sandbox_root / "skills")
            app = JarvisApp(base_dir=sandbox_root, headless=True)
            app.config.gemini_api_key = ""
            app.config.groq_api_key = ""
            app.config.openai_api_key = ""
            app.config.provider_order = ["offline"]
            try:
                t_out = app.handle_command("time kya hua")
                self.assertIn("time", t_out.lower())

                d_out = app.handle_command("system check")
                self.assertIn("JARVIS v", d_out)

                m_out = app.handle_command("remember: editor=VSCode")
                self.assertIn("Yaad", m_out)
                self.assertEqual(app.memory.get_preference("editor"), "VSCode")

                blk = app.handle_command("rm -rf /")
                self.assertIn("Safety block", blk)

                (sandbox_root / "knowledge" / "faq.md").write_text("Deploy steps: run docker compose up -d\n", encoding="utf-8")
                app.rag.index()
                kb_out = app.handle_command("knowledge search docker deploy")
                self.assertIn("docker", kb_out.lower())

                build_out = app.handle_command("build a portfolio website")
                self.assertIn("built", build_out.lower())

                st = app.run_self_test()
                self.assertTrue(st["ok"])
                self.assertGreaterEqual(st["checks"]["skills_loaded"], 7)
            finally:
                app.shutdown()


if __name__ == "__main__":
    unittest.main()
