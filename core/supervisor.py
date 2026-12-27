"""IMMUTABLE Crash Supervisor for JARVIS v4.

Wraps main.py with:
- Auto-repair of missing directories/corrupt JSON configs
- Live stderr teeing for missing module detection & safe pip auto-install
- Circuit-breaker restart guard (max 3 restarts in 60s)
- Automatic Time-Machine rollback trigger on repeated crashes
"""
from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional

BASE_DIR = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent.parent
)
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from bootstrap import ensure_default_files  # noqa: E402
from core.time_machine import TimeMachine  # noqa: E402

_IMPORT_TO_PIP = {
    "cv2": "opencv-python",
    "pil": "Pillow",
    "bs4": "beautifulsoup4",
    "yaml": "PyYAML",
    "dotenv": "python-dotenv",
    "speech_recognition": "SpeechRecognition",
}


class MCPToolSupervisor:
    """Supervisor-facing MCP policy facade for tool discovery, routing and status."""

    def __init__(self, mcp_bridge=None) -> None:
        self.mcp_bridge = mcp_bridge

    def list_mcp_tools(self, agent_name: str = "supervisor") -> list[dict]:
        if self.mcp_bridge is None or not getattr(self.mcp_bridge, "enabled", False):
            return []
        return self.mcp_bridge.get_agent_tool_schemas(agent_name=agent_name)

    def invoke_mcp_tool(
        self,
        qualified_name: str,
        arguments: Optional[dict] = None,
        agent_name: str = "supervisor",
        confirmed: bool = False,
    ) -> dict:
        if self.mcp_bridge is None or not getattr(self.mcp_bridge, "enabled", False):
            return {"ok": False, "error": "MCP unavailable (offline mode).", "offline": True}
        return self.mcp_bridge.call_tool(
            qualified_name, arguments, agent_name=agent_name, confirmed=confirmed
        )

    def get_mcp_status(self) -> dict:
        if self.mcp_bridge is None:
            return {"enabled": False, "servers": {}, "offline": True}
        return self.mcp_bridge.get_status()


def _repair_json_files() -> None:
    ensure_default_files(BASE_DIR)


def _extract_missing_module(stderr_text: str) -> Optional[str]:
    marker = "ModuleNotFoundError: No module named "
    if marker not in stderr_text:
        return None
    raw = stderr_text.split(marker, 1)[1].splitlines()[0].strip().strip("'\"`")
    mod = raw.split(".", 1)[0].strip()
    if not mod or not mod.replace("_", "").isalnum():
        return None
    return _IMPORT_TO_PIP.get(mod.lower(), mod)


def _try_install_missing_module(stderr_text: str, attempted: Optional[set[str]] = None) -> bool:
    pkg = _extract_missing_module(stderr_text)
    if not pkg:
        return False
    if attempted is not None:
        if pkg.lower() in attempted:
            return False
        attempted.add(pkg.lower())
    print(f"[SUPERVISOR] Missing module detected: {pkg}. Attempting auto-install...")
    res = subprocess.run(
        [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "-q", pkg],
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    return res.returncode == 0


def run_supervised(extra_args: list[str] | None = None) -> int:
    args = list(extra_args if extra_args is not None else sys.argv[1:])
    _repair_json_files()
    restarts: list[float] = []
    attempted_mods: set[str] = set()
    tm = TimeMachine(BASE_DIR / "snapshots")

    while True:
        cmd = [sys.executable, str(BASE_DIR / "main.py"), *args]
        stderr_lines: list[str] = []
        proc = subprocess.Popen(
            cmd,
            cwd=str(BASE_DIR),
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )

        def _tee_stderr() -> None:
            if proc.stderr is None:
                return
            for line in proc.stderr:
                stderr_lines.append(line)
                if len(stderr_lines) > 200:
                    del stderr_lines[:-200]
                if sys.stderr is not None:
                    try:
                        sys.stderr.write(line)
                        sys.stderr.flush()
                    except (OSError, ValueError):
                        pass

        reader = threading.Thread(target=_tee_stderr, daemon=True)
        reader.start()
        exit_code = proc.wait()
        reader.join(timeout=2.0)
        if exit_code == 0:
            return 0

        stderr_text = "".join(stderr_lines)
        now = time.time()
        restarts = [t for t in restarts if now - t < 60.0]
        restarts.append(now)

        crash_log = BASE_DIR / "logs" / "supervisor.log"
        crash_log.parent.mkdir(parents=True, exist_ok=True)
        with crash_log.open("a", encoding="utf-8") as fh:
            fh.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] Exit code {exit_code}\n")
            if stderr_text:
                fh.write(stderr_text[-1500:] + "\n")

        _repair_json_files()
        installed = _try_install_missing_module(stderr_text, attempted=attempted_mods)

        if len(restarts) >= 3 and not installed:
            print("[SUPERVISOR] Repeated crashes detected (circuit breaker tripped).")
            latest = tm.list_snapshots(1)
            if latest and not latest[0].get("restored"):
                snap_id = str(latest[0]["id"])
                print(f"[SUPERVISOR] Rolling back latest snapshot: {snap_id}")
                tm.restore(snap_id)
            return exit_code

        print(f"[SUPERVISOR] JARVIS exited with code {exit_code}. Restarting safely...")
        time.sleep(1.5)


if __name__ == "__main__":
    raise SystemExit(run_supervised())
