"""Tests for bootstrap auto-setup progress messages (pip mocked, no network)."""
from __future__ import annotations

import unittest
from unittest.mock import patch

import bootstrap


class TestBootstrapUX(unittest.TestCase):
    def test_bootstrap_emits_jarvis_style_progress_and_ready_message(self) -> None:
        events = []

        def fake_install(req_path, optional=False):
            return {"installed": ["demo-pkg"] if not optional else [], "fallback": [], "failed": []}

        with patch.object(bootstrap, "ensure_default_files", return_value=[]):
            with patch.object(bootstrap, "install_requirements", side_effect=fake_install):
                res = bootstrap.run_bootstrap(
                    install_optional=True,
                    progress_callback=lambda msg, pct: events.append((pct, msg)),
                )

        self.assertTrue(res["ok"])
        self.assertTrue(res["auto_setup_ready"])
        self.assertEqual(events[0][0], 10)
        self.assertEqual(events[-1][0], 100)
        self.assertIn("All systems online", events[-1][1])
        self.assertTrue(any("Optional" in msg for _, msg in events))

    def test_bootstrap_reports_warning_when_core_install_fails(self) -> None:
        def fake_fail(req_path, optional=False):
            return {"installed": [], "fallback": [], "failed": ["broken-pkg: offline"]}

        with patch.object(bootstrap, "ensure_default_files", return_value=[]):
            with patch.object(bootstrap, "install_requirements", side_effect=fake_fail):
                res = bootstrap.run_bootstrap(install_optional=False)

        self.assertTrue(res["ok"])
        self.assertFalse(res["auto_setup_ready"])
        self.assertTrue(any("miss hue" in m for m in res["messages"]))


if __name__ == "__main__":
    unittest.main()
