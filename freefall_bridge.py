"""Optional bridge from JARVIS to the Freefall Windows computer-use client.

Freefall is installed separately. We launch its native client in a visible
console so its own consent prompt and safety controls remain in the user's view.
JARVIS never auto-accepts screen sharing and never enables Drive mode.
"""
from __future__ import annotations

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


def parse_freefall_request(text: str) -> Optional[tuple[str, Optional[str], str]]:
    """Return (task, target_process, mode) for an explicit Freefall command.

    Guide is read-only; a target app makes its screen scope private.
    """

    if not isinstance(text, str):
        return None
    value = text.strip()
    if not value:
        return None

    target_match = re.match(
        r"^(?:please\s+)?(?:use\s+)?freefall\s+(?:in|on)\s+(.+?)\s+(?:to|for)\s+(.+)$",
        value,
        re.IGNORECASE,
    )
    if target_match:
        target, task = target_match.group(1).strip(), target_match.group(2).strip()
        return (task, target) if task else None

    task_match = re.match(
        r"^(?:please\s+)?(?:use\s+)?freefall\s+(?:dry[- ]?run|plan)\s+(.+)$",
        value,
        re.IGNORECASE,
    )
    if task_match:
        return task_match.group(1).strip(), None

    task_match = re.match(
        r"^(?:please\s+)?(?:use\s+)?freefall\s+(?:to\s+)?(.+)$",
        value,
        re.IGNORECASE,
    )
    if task_match:
        task = task_match.group(1).strip()
        if task:
            return task, None
    return None


def _resolve_target_process(target_app: str) -> str:
    target = re.sub(r"\s+", " ", str(target_app or "").strip())
    if not target:
        raise ValueError("A target application is required for a Background session.")
    alias = _APP_ALIASES.get(target.casefold())
    if alias:
        return alias
    if not _SAFE_PROCESS_NAME.fullmatch(target):
        raise ValueError(
            "Use a simple app/process name (for example Chrome, Notepad, or chrome.exe); "
            "paths and command-line arguments are not accepted."
        )
    return target


def run_freefall_task(
    task: str, target_app: Optional[str] = None, mode: str = "dry-run"
) -> str:
    """Start a visible Freefall session; do not claim completion before it reports it."""
    if not isinstance(task, str) or not task.strip():
        return "Freefall needs a task description."
    task = task.strip()
    if len(task) > _MAX_TASK_LENGTH:
        return f"Freefall task is too long (maximum {_MAX_TASK_LENGTH} characters)."

    mode = str(mode or "dry-run").strip().lower()
    if mode not in {"dry-run", "background", "guide"}:
        return "Freefall mode must be dry-run, background, or guide."
    if mode == "background" and not target_app:
        return "Background mode needs a target app; use 'freefall in Chrome to ...'."

    executable = shutil.which("freefall-windows") or shutil.which("freefall-windows.exe")
    if not executable:
        return (
            "Freefall is not installed or is not on PATH. Install the Windows MSI from "
            "https://github.com/walidboulanouar/freefall/releases, then restart JARVIS."
        )

    command = [
        executable,
        "--text", task,
        "--mode", mode,
        "--seconds", _SESSION_SECONDS,
    ]
    if target_app:
        try:
            process_name = _resolve_target_process(target_app)
        except ValueError as exc:
            return f"Freefall was not started: {exc}"
        command.extend(["--private", process_name])

    try:
        # A visible console is intentional: Freefall asks the user to approve
        # sharing before sending the first frame. Never pass its --yes option.
        process = subprocess.Popen(
            command,
            shell=False,
            creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010),
            close_fds=True,
        )
    except (OSError, ValueError) as exc:
        return f"Could not start Freefall ({type(exc).__name__}: {str(exc)[:180]})."

    mode_label = {
        "dry-run": "dry-run mode (plans only; no input is injected)",
        "background": "private Background mode (scoped to the selected app)",
        "guide": "read-only Guide mode (explains and points; never acts)",
    }[mode]
    scope = f" Target app: {target_app}." if target_app else ""
    return (
        f"Freefall started in a separate console (process {process.pid}) in {mode_label}.{scope} "
        "Review its sharing notice and approve it there before any screen data is sent. "
        "JARVIS has not marked the task complete; check the Freefall console for its result."
    )
