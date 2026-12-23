"""JARVIS-authored adapter for an optional external desktop automation engine.

The external engine can be installed as an optional JARVIS setup component or separately.
It is launched in a visible console so its sharing notice and stop controls
remain available to the user. JARVIS never auto-accepts screen sharing or
enables Drive mode.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from typing import Optional

_APP_ALIASES = {
    "notepad": "Notepad",
    "calculator": "CalculatorApp",
    "calc": "CalculatorApp",
    "chrome": "chrome",
    "google chrome": "chrome",
    "edge": "msedge",
    "microsoft edge": "msedge",
    "vs code": "Code",
    "visual studio code": "Code",
    "vscode": "Code",
    "paint": "mspaint",
    "file explorer": "explorer",
    "explorer": "explorer",
}
_SAFE_PROCESS_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
_MAX_TASK_LENGTH = 1200
_SESSION_SECONDS = "90"


def _find_automation_executable() -> Optional[str]:
    """Find the external engine on PATH or at its standard installation location."""
    found = shutil.which("freefall-windows") or shutil.which("freefall-windows.exe")
    if found:
        return found
    program_files = os.environ.get("ProgramW6432") or os.environ.get("ProgramFiles") or r"C:\Program Files"
    candidate = os.path.join(program_files, "Freefall", "bin", "freefall-windows.exe")
    return candidate if os.path.isfile(candidate) else None


def parse_automation_request(text: str) -> Optional[tuple[str, Optional[str], str]]:
    """Return (task, target_process, mode) for an explicit JARVIS automation command."""
    if not isinstance(text, str):
        return None
    value = text.strip()
    if not value:
        return None

    guide_target = re.match(
        r"^(?:please\s+)?(?:use\s+)?computer\s+automation\s+guide\s+(?:in|on)\s+(.+?)\s+(?:to|for)\s+(.+)$",
        value, re.IGNORECASE,
    )
    if guide_target:
        target, task = guide_target.group(1).strip(), guide_target.group(2).strip()
        return (task, target, "guide") if task else None

    guide_task = re.match(
        r"^(?:please\s+)?(?:use\s+)?computer\s+automation\s+guide\s+(?:to\s+)?(.+)$",
        value, re.IGNORECASE,
    )
    if guide_task:
        task = guide_task.group(1).strip()
        return (task, None, "guide") if task else None

    target_match = re.match(
        r"^(?:please\s+)?(?:use\s+)?computer\s+automation\s+(?:in|on)\s+(.+?)\s+(?:to|for)\s+(.+)$",
        value, re.IGNORECASE,
    )
    if target_match:
        target, task = target_match.group(1).strip(), target_match.group(2).strip()
        return (task, target, "background") if task else None

    dry_run_match = re.match(
        r"^(?:please\s+)?(?:use\s+)?computer\s+automation\s+(?:dry[- ]?run|plan)\s+(.+)$",
        value, re.IGNORECASE,
    )
    if dry_run_match:
        task = dry_run_match.group(1).strip()
        return (task, None, "dry-run") if task else None

    task_match = re.match(
        r"^(?:please\s+)?(?:use\s+)?computer\s+automation\s+(?:to\s+)?(.+)$",
        value, re.IGNORECASE,
    )
    if task_match:
        task = task_match.group(1).strip()
        return (task, None, "dry-run") if task else None
    return None


def _resolve_target_process(target_app: str) -> str:
    target = re.sub(r"\s+", " ", str(target_app or "").strip())
    if not target:
        raise ValueError("A target application is required for a private session.")
    alias = _APP_ALIASES.get(target.casefold())
    if alias:
        return alias
    if not _SAFE_PROCESS_NAME.fullmatch(target):
        raise ValueError(
            "Use a simple app/process name (for example Chrome, Notepad, or chrome.exe); "
            "paths and command-line arguments are not accepted."
        )
    return target


def run_automation_task(
    task: str, target_app: Optional[str] = None, mode: str = "dry-run"
) -> str:
    """Start a visible external automation session without claiming the task is complete."""
    if not isinstance(task, str) or not task.strip():
        return "JARVIS computer automation needs a task description."
    task = task.strip()
    if len(task) > _MAX_TASK_LENGTH:
        return f"JARVIS automation task is too long (maximum {_MAX_TASK_LENGTH} characters)."

    mode = str(mode or "dry-run").strip().lower()
    if mode not in {"dry-run", "background", "guide"}:
        return "JARVIS automation mode must be dry-run, background, or guide."
    if mode == "background" and not target_app:
        return "Background mode needs a target app; use 'computer automation in Chrome to ...'."

    process_name = None
    if target_app:
        try:
            process_name = _resolve_target_process(target_app)
        except ValueError as exc:
            return f"JARVIS automation engine was not started: {exc}"

    executable = _find_automation_executable()
    if not executable:
        return (
            "The optional automation engine is not installed or is not on PATH. Install the Windows MSI from "
            "https://github.com/walidboulanouar/freefall/releases, then restart JARVIS."
        )

    command = [
        executable, "--text", task, "--mode", mode, "--seconds", _SESSION_SECONDS,
    ]
    if process_name:
        command.extend(["--private", process_name])

    try:
        process = subprocess.Popen(
            command,
            shell=False,
            creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010),
            close_fds=True,
        )
    except (OSError, ValueError) as exc:
        return f"Could not start the automation engine ({type(exc).__name__}: {str(exc)[:180]})."

    mode_label = {
        "dry-run": "dry-run mode (plans only; no input is injected)",
        "background": "private Background mode (scoped to the selected app)",
        "guide": "read-only Guide mode (explains and points; never acts)",
    }[mode]
    scope = f" Target app: {target_app}." if process_name else ""
    return (
        f"JARVIS automation engine started in a separate console (process {process.pid}) in {mode_label}.{scope} "
        "Review its sharing notice and approve it there before any screen data is sent. "
        "JARVIS has not marked the task complete; check the automation engine console for its result."
    )
