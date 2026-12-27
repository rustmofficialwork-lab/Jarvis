"""5-Step Self-Healing Loop for JARVIS v4.

1. Capture error + traceback to data/error_log.json
2. Copy target file into sandbox/
3. Generate candidate patch (via LLMRouter or caller callback) + AST safety audit
4. Verify syntax + optional unit tests in subprocess (retries receive previous failure reason)
5. Snapshot + atomic apply & history log, or safe rollback on failure
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional

from core.llm_clients import LLMRouter
from core.safety import audit_log, check_self_edit_allowed, is_immutable_target
from core.time_machine import TimeMachine


def _strip_code_fences(text: str) -> str:
    m = re.search(r"```(?:python)?\s*\n(.*?)```", text, flags=re.DOTALL | re.IGNORECASE)
    return (m.group(1) if m else text).strip()


def _atomic_write_text(path: Path, content: str) -> None:
    tmp = path.with_suffix(path.suffix + ".jarvis.tmp")
    tmp.write_text(content, encoding="utf-8")
    tmp.replace(path)


class SelfHealingEngine:
    def __init__(
        self,
        base_dir: Path,
        data_dir: Path,
        sandbox_dir: Path,
        logs_dir: Path,
        time_machine: TimeMachine,
        llm: LLMRouter,
        max_attempts: int = 2,
    ):
        self.base_dir = Path(base_dir)
        self.data_dir = Path(data_dir)
        self.sandbox_dir = Path(sandbox_dir)
        self.logs_dir = Path(logs_dir)
        self.time_machine = time_machine
        self.llm = llm
        self.max_attempts = max(1, max_attempts)
        self.error_log_path = self.data_dir / "error_log.json"
        self.heal_history_path = self.data_dir / "heal_history.json"
        self.sandbox_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)

    def _append_json_list(self, path: Path, entry: Dict[str, object], max_items: int = 100) -> None:
        items: List[Dict[str, object]] = []
        if path.exists():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    items = raw
            except (OSError, json.JSONDecodeError):
                items = []
        items.append(entry)
        items = items[-max_items:]
        _atomic_write_text(path, json.dumps(items, indent=2, ensure_ascii=False))

    def capture_error(self, target_file: str | Path, command: str, exc: BaseException | str) -> Dict[str, object]:
        tb_str = traceback.format_exc() if isinstance(exc, BaseException) else str(exc)
        if tb_str.strip() == "NoneType: None":
            tb_str = str(exc)
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "file": str(target_file),
            "command": command,
            "error": str(exc),
            "traceback": tb_str[:2500],
        }
        self._append_json_list(self.error_log_path, entry)
        return entry

    def attempt_heal(
        self,
        target_file: Path,
        error_text: str,
        command: str = "",
        test_command: Optional[List[str]] = None,
        patch_generator: Optional[Callable[[str, str], str]] = None,
    ) -> Dict[str, object]:
        target = Path(target_file).resolve()
        if not target.exists():
            return {"ok": False, "reason": f"Target file does not exist: {target}"}

        if is_immutable_target(target, self.base_dir):
            audit_log(self.logs_dir, "heal_blocked_immutable", {"file": str(target)})
            return {"ok": False, "reason": "Immutable core file cannot be self-edited."}

        original_code = target.read_text(encoding="utf-8")
        import uuid
        sandbox_copy = self.sandbox_dir / f"{uuid.uuid4().hex[:8]}_{target.name}"
        shutil.copy2(target, sandbox_copy)

        last_reason = "No patch produced"
        prev_feedback = ""
        try:
            for attempt in range(1, self.max_attempts + 1):
                if patch_generator:
                    ctx_err = error_text if not prev_feedback else f"{error_text}\nPrevious attempt failed: {prev_feedback}"
                    candidate = patch_generator(original_code, ctx_err)
                else:
                    retry_note = f"\nPrevious attempt failed because: {prev_feedback}\nFix that issue too.\n" if prev_feedback else ""
                    prompt = (
                        f"Fix the bug in this Python file ({target.name}).\n"
                        f"Command/Context: {command}\n"
                        f"Error/Traceback:\n{error_text[:1800]}\n"
                        f"{retry_note}\n"
                        f"Current Code:\n```python\n{original_code}\n```\n"
                        "Return ONLY the complete corrected Python file inside a ```python``` block."
                    )
                    resp = self.llm.generate(
                        prompt,
                        system="You are an expert Python self-healing engineer. Keep fixes minimal, safe, and bug-free.",
                        tier="pro",
                        use_cache=False,
                        temperature=0.1,
                    )
                    if resp.provider == "offline":
                        return {"ok": False, "reason": "Offline mode: no LLM available to generate patch."}
                    candidate = _strip_code_fences(resp.text)

                allowed, reasons = check_self_edit_allowed(target, candidate, self.base_dir)
                if not allowed:
                    last_reason = f"Safety rejected patch: {'; '.join(reasons)}"
                    prev_feedback = last_reason
                    continue

                sandbox_copy.write_text(candidate, encoding="utf-8")

                # Step 4a: Compile check
                comp = subprocess.run(
                    [sys.executable, "-m", "py_compile", str(sandbox_copy)],
                    capture_output=True,
                    text=True,
                    timeout=15,
                    check=False,
                )
                if comp.returncode != 0:
                    last_reason = f"Syntax error in patch: {comp.stderr.strip()[:250]}"
                    prev_feedback = last_reason
                    continue

                # Step 5: Snapshot + atomic apply + optional test suite (with auto-rollback)
                snap_id = self.time_machine.snapshot([target], label=f"pre_heal_{target.name}")
                _atomic_write_text(target, candidate)
                if test_command:
                    tres = subprocess.run(
                        test_command,
                        cwd=str(self.base_dir),
                        capture_output=True,
                        text=True,
                        timeout=45,
                        check=False,
                    )
                    if tres.returncode != 0:
                        if snap_id:
                            self.time_machine.restore(snap_id)
                        last_reason = f"Tests failed; rolled back. {(tres.stderr or tres.stdout).strip()[:250]}"
                        prev_feedback = last_reason
                        continue

                record = {
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "file": str(target.relative_to(self.base_dir).as_posix()) if target.is_relative_to(self.base_dir) else str(target),
                    "command": command,
                    "snapshot_id": snap_id,
                    "attempt": attempt,
                    "status": "healed",
                }
                self._append_json_list(self.heal_history_path, record)
                audit_log(self.logs_dir, "self_heal_applied", record)
                return {"ok": True, **record}
        finally:
            sandbox_copy.unlink(missing_ok=True)

        fail_rec = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "file": str(target),
            "command": command,
            "status": "failed",
            "reason": last_reason,
        }
        self._append_json_list(self.heal_history_path, fail_rec)
        return {"ok": False, "reason": last_reason}

    def history(self, limit: int = 20) -> List[Dict[str, object]]:
        if not self.heal_history_path.exists():
            return []
        try:
            raw = json.loads(self.heal_history_path.read_text(encoding="utf-8"))
            return list(reversed(raw[-limit:])) if isinstance(raw, list) else []
        except (OSError, json.JSONDecodeError):
            return []

    def recent_errors(self, limit: int = 20) -> List[Dict[str, object]]:
        if not self.error_log_path.exists():
            return []
        try:
            raw = json.loads(self.error_log_path.read_text(encoding="utf-8"))
            return list(reversed(raw[-limit:])) if isinstance(raw, list) else []
        except (OSError, json.JSONDecodeError):
            return []
