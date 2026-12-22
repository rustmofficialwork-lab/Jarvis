import ast
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BRAIN = (ROOT / "brain.py").read_text(encoding="utf-8")
MAIN = (ROOT / "main.py").read_text(encoding="utf-8")


class RuntimeFixRegressionTests(unittest.TestCase):
    def test_live_search_retrieves_results_not_only_opens_google(self):
        self.assertIn("from ddgs import DDGS", BRAIN)
        self.assertIn("client.text(clean_query", BRAIN)
        self.assertIn("_perform_live_web_search(payload, open_browser=True)", BRAIN)

    def test_current_data_requests_inject_live_results_into_prompt(self):
        self.assertIn("wants_live_data = _wants_live_data(low)", BRAIN)
        self.assertIn("LIVE WEB RESULTS", BRAIN)
        self.assertIn("_perform_live_web_search(clean_user", BRAIN)

    def test_app_launch_does_not_claim_success_without_window_verification(self):
        tree = ast.parse(BRAIN)
        fn = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                  and node.name == "_observe_act_verify_launch")
        source = ast.get_source_segment(BRAIN, fn) or ""
        self.assertIn("could not verify", source)
        self.assertNotIn("if fallback_fn is not None and fallback_fn():", source)

    def test_online_indicator_refreshes_after_streamed_response(self):
        tree = ast.parse(MAIN)
        worker = next(node for node in tree.body if isinstance(node, ast.ClassDef)
                      and node.name == "BrainWorker")
        run = next(node for node in worker.body if isinstance(node, ast.FunctionDef)
                   and node.name == "run")
        source = ast.get_source_segment(MAIN, run) or ""
        self.assertIn("online_now = is_online(0.35)", source)
        self.assertIn("self.finished.emit(online_now, spoke_any", source)

    def test_office_app_aliases_use_discovered_install_paths(self):
        tree = ast.parse(BRAIN)
        fn = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                  and node.name == "open_target_app_or_site")
        source = ast.get_source_segment(BRAIN, fn) or ""
        for executable in ("WINWORD.EXE", "EXCEL.EXE", "POWERPNT.EXE"):
            with self.subTest(executable=executable):
                self.assertIn(executable, source)
        self.assertIn('os.path.join(prog_files, "Microsoft Office", "root", "Office16"', source)
        self.assertIn("_observe_act_verify_launch(", source)

    def test_redundant_network_probe_removed_before_streaming(self):
        tree = ast.parse(MAIN)
        worker = next(node for node in tree.body if isinstance(node, ast.ClassDef)
                      and node.name == "BrainWorker")
        run = next(node for node in worker.body if isinstance(node, ast.FunctionDef)
                   and node.name == "run")
        source = ast.get_source_segment(MAIN, run) or ""
        stream_pos = source.find("stream_gemma_sentences(cleaned)")
        self.assertGreaterEqual(stream_pos, 0)
        self.assertNotIn("online_now = is_online(0.35)\n            play_zero_delay_chime()", source)


if __name__ == "__main__":
    unittest.main()
