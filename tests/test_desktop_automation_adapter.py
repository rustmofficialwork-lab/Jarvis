from __future__ import annotations

import subprocess
import unittest
from unittest.mock import Mock, patch

import desktop_automation_adapter as bridge


class DesktopAutomationAdapterTests(unittest.TestCase):
    def test_parse_automation_requests(self):
        cases = [
            ("use computer automation to inspect the current page", ("inspect the current page", None, "dry-run")),
            ("computer automation dry run summarize this screen", ("summarize this screen", None, "dry-run")),
            ("computer automation in Chrome to find the settings page", ("find the settings page", "Chrome", "background")),
            ("please use computer automation on Microsoft Edge for a search", ("a search", "Microsoft Edge", "background")),
            ("computer automation guide explain this error", ("explain this error", None, "guide")),
            ("computer automation guide in Chrome to explain this page", ("explain this page", "Chrome", "guide")),
        ]
        for command, expected in cases:
            with self.subTest(command=command):
                self.assertEqual(bridge.parse_automation_request(command), expected)

    def test_unrelated_text_is_not_routed(self):
        self.assertIsNone(bridge.parse_automation_request("open Chrome"))
        self.assertIsNone(bridge.parse_automation_request(""))

    def test_default_launch_is_dry_run_and_keeps_consent(self):
        process = Mock(pid=1234)
        with patch.object(bridge.shutil, "which", return_value="C:/Freefall/freefall-windows.exe"), patch.object(
            bridge.subprocess, "Popen", return_value=process
        ) as popen:
            reply = bridge.run_automation_task("inspect the page")

        command = popen.call_args.args[0]
        self.assertEqual(command[command.index("--mode") + 1], "dry-run")
        self.assertNotIn("--private", command)
        self.assertNotIn("--yes", command)
        self.assertFalse(popen.call_args.kwargs["shell"])
        self.assertEqual(
            popen.call_args.kwargs["creationflags"],
            getattr(subprocess, "CREATE_NEW_CONSOLE", 0x10),
        )
        self.assertIn("not marked the task complete", reply)

    def test_guide_mode_is_read_only_and_can_be_private(self):
        with patch.object(bridge.shutil, "which", return_value="freefall-windows.exe"), patch.object(
            bridge.subprocess, "Popen", return_value=Mock(pid=6)
        ) as popen:
            reply = bridge.run_automation_task("explain this page", target_app="Chrome", mode="guide")

        command = popen.call_args.args[0]
        self.assertEqual(command[command.index("--mode") + 1], "guide")
        self.assertEqual(command[command.index("--private") + 1], "chrome")
        self.assertIn("never acts", reply)

    def test_background_requires_a_target_app(self):
        with patch.object(bridge.shutil, "which", return_value="freefall-windows.exe"), patch.object(
            bridge.subprocess, "Popen"
        ) as popen:
            reply = bridge.run_automation_task("do something", mode="background")
        self.assertIn("needs a target app", reply)
        popen.assert_not_called()

    def test_target_app_uses_private_background_mode(self):
        with patch.object(bridge.shutil, "which", return_value="freefall-windows.exe"), patch.object(
            bridge.subprocess, "Popen", return_value=Mock(pid=5)
        ) as popen:
            bridge.run_automation_task("type hello", target_app="Chrome", mode="background")

        command = popen.call_args.args[0]
        self.assertEqual(command[command.index("--mode") + 1], "background")
        self.assertEqual(command[command.index("--private") + 1], "chrome")

    def test_rejects_paths_as_target_apps(self):
        with patch.object(bridge.shutil, "which", return_value="freefall-windows.exe"), patch.object(
            bridge.subprocess, "Popen"
        ) as popen:
            reply = bridge.run_automation_task("type hello", target_app="C:/Windows/notepad.exe")

        self.assertIn("paths and command-line arguments are not accepted", reply)
        popen.assert_not_called()

    def test_missing_automation_engine_is_reported_without_launch(self):
        with patch.object(bridge.shutil, "which", return_value=None), patch.object(
            bridge.subprocess, "Popen"
        ) as popen:
            reply = bridge.run_automation_task("inspect the page")

        self.assertIn("not installed or is not on PATH", reply)
        popen.assert_not_called()


    def test_rejects_invalid_mode_and_oversized_task(self):
        with patch.object(bridge.shutil, "which", return_value="freefall-windows.exe"), patch.object(
            bridge.subprocess, "Popen"
        ) as popen:
            invalid_mode = bridge.run_automation_task("inspect", mode="drive")
            oversized = bridge.run_automation_task("x" * (bridge._MAX_TASK_LENGTH + 1))

        self.assertIn("mode must be", invalid_mode)
        self.assertIn("too long", oversized)
        popen.assert_not_called()

    def test_reports_client_start_failure_without_claiming_success(self):
        with patch.object(bridge.shutil, "which", return_value="freefall-windows.exe"), patch.object(
            bridge.subprocess, "Popen", side_effect=OSError("blocked by Windows")
        ):
            reply = bridge.run_automation_task("inspect the page")

        self.assertIn("Could not start the automation engine", reply)
        self.assertIn("OSError", reply)


    def test_finds_standard_msi_install_when_path_is_stale(self):
        with patch.object(bridge.shutil, "which", return_value=None), patch.dict(
            bridge.os.environ, {"ProgramW6432": "C:/Program Files"}
        ), patch.object(bridge.os.path, "isfile", return_value=True):
            executable = bridge._find_automation_executable()

        self.assertEqual(
            executable,
            bridge.os.path.join("C:/Program Files", "Freefall", "bin", "freefall-windows.exe"),
        )


if __name__ == "__main__":
    unittest.main()
