import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class LauncherAndUpdaterManifestTests(unittest.TestCase):
    def test_launcher_checks_langgraph_before_starting(self):
        launcher = (ROOT / "Start_Jarvis.bat").read_text(encoding="utf-8")
        self.assertRegex(launcher, r"import [^\r\n]*\blanggraph\b")

    def test_updater_manifest_includes_task_engine(self):
        manifest = json.loads((ROOT / "version.json").read_text(encoding="utf-8"))
        self.assertIn("agent_engine.py", manifest["files"])
        self.assertIn("desktop_automation_adapter.py", manifest["files"])

    def test_release_validation_compiles_task_engine(self):
        release_script = (ROOT / "release.ps1").read_text(encoding="utf-8")
        self.assertIn("py_compile main.py brain.py local_llm.py agent_engine.py", release_script)
        self.assertIn('"desktop_automation_adapter.py"', release_script)


if __name__ == "__main__":
    unittest.main()
