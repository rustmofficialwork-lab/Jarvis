"""Everyday productivity skill: safe AST math calculator, SQLite to-do list, and clipboard."""
from __future__ import annotations

import ast
import math
import operator
import os
import shutil
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.db import open_db
from core.memory import is_sensitive_memory

SKILL_DESCRIPTION = "Safe math calculator, persistent to-do task manager, and OS clipboard helpers."
SKILL_ACTIONS = ["calculate", "add_todo", "list_todos", "complete_todo", "clipboard_read", "clipboard_write"]

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}
_SAFE_FUNCS = {
    "abs": abs,
    "round": round,
    "min": min,
    "max": max,
    "sqrt": math.sqrt,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "log": math.log,
    "log10": math.log10,
    "floor": math.floor,
    "ceil": math.ceil,
}
_SAFE_CONSTS = {
    "pi": math.pi,
    "e": math.e,
    "tau": math.tau,
}


def _eval_math_node(node: ast.AST) -> float:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return float(node.value)
    if isinstance(node, ast.Name) and node.id in _SAFE_CONSTS:
        return float(_SAFE_CONSTS[node.id])
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return float(_UNARY_OPS[type(node.op)](_eval_math_node(node.operand)))
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left = _eval_math_node(node.left)
        right = _eval_math_node(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 1000:
            raise ValueError("Exponent too large.")
        return float(_BIN_OPS[type(node.op)](left, right))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _SAFE_FUNCS:
        args = [_eval_math_node(a) for a in node.args]
        return float(_SAFE_FUNCS[node.func.id](*args))
    raise ValueError(f"Unsupported math expression element: {type(node).__name__}")


def calculate(expression: str) -> Dict[str, object]:
    """Safely evaluate a mathematical expression using Python AST (no eval)."""
    clean = (expression or "").strip()
    if not clean or len(clean) > 200:
        return {"ok": False, "error": "Provide a valid math expression (1-200 chars)."}
    try:
        tree = ast.parse(clean, mode="eval")
        val = _eval_math_node(tree.body)
        if math.isfinite(val) and val.is_integer():
            formatted = str(int(val))
        else:
            formatted = f"{val:.6g}"
        return {"ok": True, "expression": clean, "result": val, "output": f"{clean} = {formatted}"}
    except Exception as exc:
        return {"ok": False, "expression": clean, "error": f"Calculation error: {exc}"}


def _todo_db_path(context: Optional[Dict[str, object]] = None) -> Path:
    if isinstance(context, dict):
        cfg = context.get("config")
        if cfg is not None and hasattr(cfg, "data_dir"):
            return Path(cfg.data_dir) / "jarvis.db"
    return Path("data") / "jarvis.db"


def _ensure_todos_table(db_path: Path) -> None:
    with closing(open_db(db_path)) as conn, conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS todos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task TEXT NOT NULL,
                priority TEXT DEFAULT 'normal',
                done INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL,
                completed_at REAL
            )
            """
        )


def add_todo(task: str, priority: str = "normal", context: Optional[Dict[str, object]] = None) -> Dict[str, object]:
    """Add a persistent to-do item to JARVIS's local SQLite database."""
    clean = (task or "").strip()
    if not clean:
        return {"ok": False, "error": "Task cannot be empty."}
    if is_sensitive_memory(clean):
        return {"ok": False, "error": "Sensitive credentials cannot be stored in to-do tasks."}
    prio = (priority or "normal").strip().lower()
    if prio not in {"low", "normal", "high"}:
        prio = "normal"
    db_path = _todo_db_path(context)
    _ensure_todos_table(db_path)
    with closing(open_db(db_path)) as conn, conn:
        cur = conn.execute(
            "INSERT INTO todos (task, priority, done, created_at) VALUES (?, ?, 0, ?)",
            (clean[:300], prio, time.time()),
        )
        tid = int(cur.lastrowid)
    return {"ok": True, "id": tid, "task": clean, "priority": prio, "output": f"Added to-do #{tid} [{prio}]: {clean}"}


def list_todos(include_done: bool = False, context: Optional[Dict[str, object]] = None) -> Dict[str, object]:
    """List pending (or all) to-do items."""
    db_path = _todo_db_path(context)
    _ensure_todos_table(db_path)
    with closing(open_db(db_path)) as conn, conn:
        if include_done:
            rows = conn.execute(
                "SELECT id, task, priority, done FROM todos ORDER BY done ASC, id DESC LIMIT 50"
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, task, priority, done FROM todos WHERE done = 0 ORDER BY id DESC LIMIT 50"
            ).fetchall()
    items: List[Dict[str, object]] = [
        {"id": int(r[0]), "task": str(r[1]), "priority": str(r[2]), "done": bool(r[3])}
        for r in rows
    ]
    if not items:
        return {"ok": True, "todos": [], "output": "No pending to-do tasks."}
    lines = [
        f"#{it['id']} [{'x' if it['done'] else ' '}] ({it['priority']}) {it['task']}"
        for it in items
    ]
    return {"ok": True, "todos": items, "output": "\n".join(lines)}


def complete_todo(todo_id: int, context: Optional[Dict[str, object]] = None) -> Dict[str, object]:
    """Mark a to-do item as completed by ID."""
    db_path = _todo_db_path(context)
    _ensure_todos_table(db_path)
    with closing(open_db(db_path)) as conn, conn:
        cur = conn.execute(
            "UPDATE todos SET done = 1, completed_at = ? WHERE id = ?",
            (time.time(), int(todo_id)),
        )
        updated = cur.rowcount > 0
    if not updated:
        return {"ok": False, "error": f"To-do #{todo_id} not found."}
    return {"ok": True, "id": int(todo_id), "output": f"Marked to-do #{todo_id} as completed."}


def clipboard_read() -> Dict[str, object]:
    """Read plain text from the OS clipboard if available."""
    try:
        if os.name == "nt":
            res = subprocess.run(["powershell", "-NoProfile", "-Command", "Get-Clipboard"], capture_output=True, text=True, timeout=5, check=False)
            if res.returncode == 0:
                return {"ok": True, "output": res.stdout.strip()[:4000]}
        elif sys.platform == "darwin" and shutil.which("pbpaste"):
            res = subprocess.run(["pbpaste"], capture_output=True, text=True, timeout=5, check=False)
            if res.returncode == 0:
                return {"ok": True, "output": res.stdout.strip()[:4000]}
        else:
            for cmd in (["xclip", "-selection", "clipboard", "-o"], ["xsel", "--clipboard", "--output"]):
                if shutil.which(cmd[0]):
                    res = subprocess.run(cmd, capture_output=True, text=True, timeout=5, check=False)
                    if res.returncode == 0:
                        return {"ok": True, "output": res.stdout.strip()[:4000]}
        return {"ok": False, "error": "Clipboard tool is unavailable on this display/OS."}
    except Exception as exc:
        return {"ok": False, "error": f"Clipboard read failed: {exc}"}


def clipboard_write(text: str) -> Dict[str, object]:
    """Copy plain text to the OS clipboard if available."""
    clean = str(text or "")
    if not clean:
        return {"ok": False, "error": "Nothing to copy."}
    if is_sensitive_memory(clean):
        return {"ok": False, "error": "Refused to copy credential-like secret via assistant clipboard action."}
    try:
        if os.name == "nt":
            res = subprocess.run(["clip"], input=clean, text=True, timeout=5, check=False)
            if res.returncode == 0:
                return {"ok": True, "output": f"Copied {len(clean)} chars to clipboard."}
        elif sys.platform == "darwin" and shutil.which("pbcopy"):
            res = subprocess.run(["pbcopy"], input=clean, text=True, timeout=5, check=False)
            if res.returncode == 0:
                return {"ok": True, "output": f"Copied {len(clean)} chars to clipboard."}
        else:
            for cmd in (["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]):
                if shutil.which(cmd[0]):
                    res = subprocess.run(cmd, input=clean, text=True, timeout=5, check=False)
                    if res.returncode == 0:
                        return {"ok": True, "output": f"Copied {len(clean)} chars to clipboard."}
        return {"ok": False, "error": "Clipboard tool is unavailable on this display/OS."}
    except Exception as exc:
        return {"ok": False, "error": f"Clipboard write failed: {exc}"}
