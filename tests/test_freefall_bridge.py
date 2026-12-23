from __future__ import annotations

import subprocess
from unittest.mock import Mock

import pytest

import freefall_bridge as bridge


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("use Freefall to inspect the current page", ("inspect the current page", None)),
        ("freefall dry run summarize this screen", ("summarize this screen", None)),
        ("freefall in Chrome to find the settings page", ("find the settings page", "Chrome")),
        ("please use freefall on Microsoft Edge for a search", ("a search", "Microsoft Edge")),
    ],
)
def test_parse_freefall_request(command, expected):
    assert bridge.parse_freefall_request(command) == expected


def test_unrelated_text_is_not_routed():
    assert bridge.parse_freefall_request("open Chrome") is None
    assert bridge.parse_freefall_request("") is None


def test_default_launch_is_dry_run_and_keeps_consent(monkeypatch):
    monkeypatch.setattr(bridge.shutil, "which", lambda name: "C:/Freefall/freefall-windows.exe")
    process = Mock(pid=1234)
    popen = Mock(return_value=process)
    monkeypatch.setattr(bridge.subprocess, "Popen", popen)

    reply = bridge.run_freefall_task("inspect the page")

    command = popen.call_args.args[0]
    assert command[command.index("--mode") + 1] == "dry-run"
    assert "--private" not in command
    assert "--yes" not in command
    assert popen.call_args.kwargs["shell"] is False
    assert popen.call_args.kwargs["creationflags"] == getattr(subprocess, "CREATE_NEW_CONSOLE", 0x10)
    assert "not marked the task complete" in reply


def test_target_app_uses_private_background_mode(monkeypatch):
    monkeypatch.setattr(bridge.shutil, "which", lambda _name: "freefall-windows.exe")
    popen = Mock(return_value=Mock(pid=5))
    monkeypatch.setattr(bridge.subprocess, "Popen", popen)

    bridge.run_freefall_task("type hello", target_app="Chrome")

    command = popen.call_args.args[0]
    assert command[command.index("--mode") + 1] == "background"
    assert command[command.index("--private") + 1] == "chrome"


def test_rejects_paths_as_target_apps(monkeypatch):
    monkeypatch.setattr(bridge.shutil, "which", lambda _name: "freefall-windows.exe")
    popen = Mock()
    monkeypatch.setattr(bridge.subprocess, "Popen", popen)

    reply = bridge.run_freefall_task("type hello", target_app="C:/Windows/notepad.exe")

    assert "paths and command-line arguments are not accepted" in reply
    popen.assert_not_called()


def test_missing_freefall_is_reported_without_launch(monkeypatch):
    monkeypatch.setattr(bridge.shutil, "which", lambda _name: None)
    popen = Mock()
    monkeypatch.setattr(bridge.subprocess, "Popen", popen)

    reply = bridge.run_freefall_task("inspect the page")

    assert "not installed or is not on PATH" in reply
    popen.assert_not_called()
