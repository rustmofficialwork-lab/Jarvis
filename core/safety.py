"""IMMUTABLE Safety Gatekeeper for JARVIS v5.9.1.

Assistant self-editing and self-healing routines are strictly forbidden from
modifying this file or core/supervisor.py.
"""
from __future__ import annotations

import ast
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Set, Tuple

from config import IMMUTABLE_FILES

BLOCKED_COMMAND_PATTERNS = [
    r"\brm\s+-rf\s+/(?:\s|$|\*)",
    r"\bformat\s+[a-z]:",
    r"\bdiskpart\b",
    r"\bmkfs\.",
    r"\bdel\s+/f\s+/s\s+/q\s+[a-z]:\\",
    r"\brd\s+/s\s+/q\s+[a-z]:\\windows",
    r"\breg\s+delete\s+hklm",
    r"\bbcdedit\b",
    r":\(\)\{\s*:\|:\&\s*\};:",
    r"curl\s+.*\|\s*(?:sh|bash|powershell)",
    r"wget\s+.*\|\s*(?:sh|bash|powershell)",
    r"invoke-expression\s*\(\s*new-object",
]

CONFIRM_COMMAND_PATTERNS = [
    r"\bshutdown\b",
    r"\brestart\b",
    r"\breboot\b",
    r"\bdel\b",
    r"\brm\b",
    r"\bremove-item\b",
    r"\btaskkill\b",
    r"\breg\s+add\b",
    r"\bgit\s+push\s+--force\b",
    r"\bpip\s+uninstall\b",
]

BLOCKED_IMPORTS: Set[str] = {
    "ctypes",
    "winreg",
    "paramiko",
    "ftplib",
    "telnetlib",
}

BLOCKED_CALL_NAMES: Set[str] = {
    "eval",
    "exec",
    "__import__",
}

BLOCKED_ATTR_CALLS: Set[str] = {
    "os.system",
    "shutil.rmtree",
    "subprocess.Popen",
    "importlib.import_module",
}


@dataclass
class SafetyVerdict:
    allowed: bool
    risk: str  # "safe" | "confirm" | "blocked"
    reasons: List[str]


def is_immutable_target(target_path: str | Path, base_dir: Path) -> bool:
    """Check whether a file path points to an immutable core file."""
    raw = str(target_path).replace("\\", "/")
    try:
        resolved = Path(raw).resolve()
        base = base_dir.resolve()
        rel = resolved.relative_to(base).as_posix()
    except ValueError:
        rel = re.sub(r"^(?:\./)+", "", raw)
    normalized = {p.replace("\\", "/").lower() for p in IMMUTABLE_FILES}
    return rel.lower() in normalized


def is_path_within(path: str | Path, root: Path) -> bool:
    """Prevent path traversal outside allowed root directory."""
    try:
        Path(path).resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def classify_command(command: str) -> SafetyVerdict:
    """Classify a shell command or action description by risk level."""
    text = (command or "").strip().lower()
    reasons: List[str] = []
    if not text:
        return SafetyVerdict(allowed=False, risk="blocked", reasons=["Empty command"])

    for pat in BLOCKED_COMMAND_PATTERNS:
        if re.search(pat, text, flags=re.IGNORECASE):
            reasons.append(f"Blocked pattern matched: {pat}")
    if reasons:
        return SafetyVerdict(allowed=False, risk="blocked", reasons=reasons)

    for pat in CONFIRM_COMMAND_PATTERNS:
        if re.search(pat, text, flags=re.IGNORECASE):
            reasons.append(f"Sensitive action matched: {pat}")
    if reasons:
        return SafetyVerdict(allowed=True, risk="confirm", reasons=reasons)

    return SafetyVerdict(allowed=True, risk="safe", reasons=[])


def _is_write_open_call(node: ast.Call) -> bool:
    mode_arg: str | None = None
    if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str):
        mode_arg = node.args[1].value
    for kw in node.keywords:
        if kw.arg == "mode" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
            mode_arg = kw.value.value
    if not mode_arg:
        return False
    return any(ch in mode_arg.lower() for ch in ("w", "a", "x", "+"))


def validate_generated_code(code: str, allow_subprocess: bool = False) -> SafetyVerdict:
    """Static AST audit for auto-generated skills and self-healing patches."""
    reasons: List[str] = []
    if not code or not code.strip():
        return SafetyVerdict(allowed=False, risk="blocked", reasons=["Empty source code"])

    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return SafetyVerdict(
            allowed=False,
            risk="blocked",
            reasons=[f"SyntaxError at line {exc.lineno}: {exc.msg}"],
        )

    module_aliases: Dict[str, str] = {}
    symbol_aliases: Dict[str, str] = {}

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in BLOCKED_IMPORTS:
                    reasons.append(f"Disallowed import: {alias.name}")
                local_name = alias.asname or root
                module_aliases[local_name] = alias.name if alias.asname else root
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            root = mod.split(".")[0]
            if root in BLOCKED_IMPORTS:
                reasons.append(f"Disallowed import from: {node.module}")
            for alias in node.names:
                local_name = alias.asname or alias.name
                if mod:
                    symbol_aliases[local_name] = f"{mod}.{alias.name}"

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                fname = node.func.id
                if fname in BLOCKED_CALL_NAMES:
                    reasons.append(f"Disallowed builtin call: {fname}()")
                resolved = symbol_aliases.get(fname, "")
                if resolved in BLOCKED_ATTR_CALLS:
                    if not (allow_subprocess and resolved == "subprocess.Popen"):
                        reasons.append(f"Disallowed call: {resolved}()")
                if fname == "open" and _is_write_open_call(node):
                    first_arg = node.args[0] if node.args else None
                    if isinstance(first_arg, ast.Constant) and isinstance(first_arg.value, str):
                        val_norm = first_arg.value.replace("\\", "/").lower()
                        for im in IMMUTABLE_FILES:
                            if im.lower() in val_norm:
                                reasons.append(f"Attempt to write immutable file: {im}")
            elif isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
                mod_name = module_aliases.get(node.func.value.id, node.func.value.id)
                dotted = f"{mod_name}.{node.func.attr}"
                if dotted in BLOCKED_ATTR_CALLS:
                    if allow_subprocess and dotted == "subprocess.Popen":
                        continue
                    reasons.append(f"Disallowed call: {dotted}()")

    for im in IMMUTABLE_FILES:
        escaped = re.escape(im).replace("/", r"[/\\]")
        if re.search(rf"open\([^)]*{escaped}[^)]*['\"][waxr+]*[wax+]", code, flags=re.IGNORECASE):
            reasons.append(f"Attempt to write immutable file: {im}")

    deduped = list(dict.fromkeys(reasons))
    if deduped:
        return SafetyVerdict(allowed=False, risk="blocked", reasons=deduped)
    return SafetyVerdict(allowed=True, risk="safe", reasons=[])


def check_self_edit_allowed(target_path: str | Path, code: str, base_dir: Path) -> Tuple[bool, List[str]]:
    """Combined gate for self-healing and dynamic skill synthesis."""
    if is_immutable_target(target_path, base_dir):
        return False, [f"Target is immutable core file: {target_path}"]
    if not is_path_within(target_path, base_dir):
        return False, [f"Target path escapes JARVIS directory: {target_path}"]
    verdict = validate_generated_code(code)
    return verdict.allowed, verdict.reasons


def audit_log(logs_dir: Path, event: str, detail: dict) -> None:
    """Append a structured JSONL audit event."""
    try:
        logs_dir.mkdir(parents=True, exist_ok=True)
        path = logs_dir / "safety_audit.jsonl"
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "event": event,
            "detail": detail,
        }
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass
