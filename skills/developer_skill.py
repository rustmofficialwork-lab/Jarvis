"""Developer utilities: syntax check, git status, and autonomous project builder."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Dict, Optional

SKILL_DESCRIPTION = "Syntax-check Python files, inspect git status, and build starter projects."
SKILL_ACTIONS = ["check_syntax", "git_status", "build_project"]


def check_syntax(path: str) -> Dict[str, object]:
    target = Path(path).expanduser().resolve()
    if not target.exists():
        return {"ok": False, "error": f"Path not found: {target}"}
    res = subprocess.run(
        [sys.executable, "-m", "py_compile", str(target)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
        creationflags=0x08000000 if os.name == "nt" else 0,
    )
    if res.returncode == 0:
        return {"ok": True, "output": f"Syntax OK: {target.name}"}
    return {"ok": False, "error": res.stderr.strip()}


def git_status(repo_dir: str = ".") -> Dict[str, object]:
    res = subprocess.run(
        ["git", "-C", repo_dir, "status", "--short"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
        creationflags=0x08000000 if os.name == "nt" else 0,
    )
    if res.returncode != 0:
        return {"ok": False, "error": res.stderr.strip() or "Not a git repository"}
    out = res.stdout.strip() or "Working tree clean"
    return {"ok": True, "output": out}


def build_project(request: str, context: Optional[Dict[str, object]] = None) -> Dict[str, object]:
    if not context or not context.get("builder"):
        return {"ok": False, "error": "Builder service not attached"}
    return context["builder"].build_project(request, open_preview=False)
