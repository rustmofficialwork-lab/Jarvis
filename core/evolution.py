"""Controlled Self-Evolution & Auto-Upgrade Engine for JARVIS v5.2.

Reuses the existing SelfHealingEngine, TimeMachine, LLMRouter, and immutable
safety checks to let JARVIS:
1. Diagnose recurring bugs, syntax issues, and provider/skill health.
2. Propose targeted bug fixes or new draft skills in a tracked queue.
3. Verify candidates in sandbox (AST safety check + syntax + optional tests).
4. Apply upgrades ONLY after explicit confirmation + Time-Machine snapshot.
5. Roll back cleanly if anything fails or the user reverts.

Immutable core files (core/safety.py, core/supervisor.py) can never be edited.
"""
from __future__ import annotations

import json
import py_compile
import re
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional

from core.llm_clients import LLMRouter
from core.safety import audit_log, is_immutable_target, validate_generated_code
from core.self_healing import SelfHealingEngine, _atomic_write_text, _strip_code_fences
from core.time_machine import TimeMachine


@dataclass
class EvolutionProposal:
    id: str
    kind: str  # "patch" | "skill"
    title: str
    goal: str
    target_file: str = ""
    error_context: str = ""
    status: str = "pending_approval"  # "pending_approval" | "applied" | "failed" | "rejected" | "rolled_back"
    snapshot_id: str = ""
    result_note: str = ""
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class SelfEvolutionEngine:
    """Safe, snapshot-backed self-diagnosis and self-upgrade orchestrator."""

    def __init__(
        self,
        base_dir: Path,
        data_dir: Path,
        drafts_dir: Path,
        sandbox_dir: Path,
        logs_dir: Path,
        time_machine: TimeMachine,
        self_healer: SelfHealingEngine,
        llm: LLMRouter,
    ):
        self.base_dir = Path(base_dir).resolve()
        self.data_dir = Path(data_dir)
        self.drafts_dir = Path(drafts_dir)
        self.sandbox_dir = Path(sandbox_dir)
        self.logs_dir = Path(logs_dir)
        self.time_machine = time_machine
        self.self_healer = self_healer
        self.llm = llm
        self.proposals_path = self.data_dir / "evolution_proposals.json"
        self.history_path = self.data_dir / "evolution_history.json"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.drafts_dir.mkdir(parents=True, exist_ok=True)
        self.sandbox_dir.mkdir(parents=True, exist_ok=True)

    def _load_json_list(self, path: Path) -> List[Dict[str, object]]:
        if not path.exists():
            return []
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, list) else []
        except (OSError, json.JSONDecodeError):
            return []

    def _save_json_list(self, path: Path, items: List[Dict[str, object]], max_items: int = 100) -> None:
        _atomic_write_text(path, json.dumps(items[-max_items:], indent=2, ensure_ascii=False))

    def _is_within_base(self, target: Path) -> bool:
        try:
            target.resolve().relative_to(self.base_dir)
            return True
        except ValueError:
            return False

    def audit_health(self) -> Dict[str, object]:
        """Scan recent errors, provider health, and Python syntax for upgrade candidates."""
        recent_errors = self.self_healer.recent_errors(limit=20)
        provider_status = self.llm.get_provider_status()

        # Group recurring error counts by file
        error_counts: Dict[str, int] = {}
        for err in recent_errors:
            fpath = str(err.get("file", "")).strip()
            if fpath:
                error_counts[fpath] = error_counts.get(fpath, 0) + 1

        # Quick compile check on core/ and skills/
        syntax_issues: List[Dict[str, str]] = []
        for folder in ("core", "skills"):
            root = self.base_dir / folder
            if not root.exists():
                continue
            for py_file in sorted(root.rglob("*.py")):
                try:
                    py_compile.compile(str(py_file), doraise=True)
                except py_compile.PyCompileError as exc:
                    syntax_issues.append({"file": str(py_file), "error": str(exc)[:240]})

        unhealthy_providers = [
            name
            for name, info in provider_status.items()
            if info.get("configured") and info.get("status") in {"inactive", "cooldown"}
        ]
        recommendations: List[str] = []
        for issue in syntax_issues:
            recommendations.append(f"Fix syntax error in {issue['file']}")
        for fpath, cnt in sorted(error_counts.items(), key=lambda kv: -kv[1])[:5]:
            if cnt >= 2:
                recommendations.append(f"Inspect recurring errors ({cnt}x) in {fpath}")
        for prov in unhealthy_providers:
            recommendations.append(f"Check API key/rate limit for provider '{prov}'")

        return {
            "ok": len(syntax_issues) == 0,
            "recent_error_count": len(recent_errors),
            "recurring_error_files": error_counts,
            "syntax_issues": syntax_issues,
            "unhealthy_providers": unhealthy_providers,
            "recommendations": recommendations,
            "pending_proposals": len(self.list_proposals(status="pending_approval")),
        }

    def propose_upgrade(
        self,
        goal: str,
        title: str = "",
        kind: str = "skill",
        target_file: Optional[str | Path] = None,
        error_context: str = "",
    ) -> Dict[str, object]:
        """Register a pending upgrade or bug-fix proposal without modifying any code."""
        clean_goal = (goal or "").strip()
        if not clean_goal:
            return {"ok": False, "error": "Proposal goal cannot be empty."}
        clean_kind = kind.strip().lower()
        if clean_kind not in {"patch", "skill"}:
            return {"ok": False, "error": f"Unsupported proposal kind: {kind}"}

        resolved_target = ""
        if clean_kind == "patch":
            if not target_file:
                return {"ok": False, "error": "Patch proposals require a target_file."}
            tpath = Path(target_file)
            if not tpath.is_absolute():
                tpath = self.base_dir / tpath
            tpath = tpath.resolve()
            if not self._is_within_base(tpath):
                return {"ok": False, "error": "Target file is outside the JARVIS workspace."}
            if is_immutable_target(tpath, self.base_dir):
                audit_log(self.logs_dir, "evolution_blocked_immutable", {"file": str(tpath)})
                return {"ok": False, "blocked": True, "error": f"Refused to modify immutable core file: {tpath.name}"}
            resolved_target = str(tpath)

        prop = EvolutionProposal(
            id=f"evo-{uuid.uuid4().hex[:8]}",
            kind=clean_kind,
            title=(title.strip() or clean_goal[:70]),
            goal=clean_goal,
            target_file=resolved_target,
            error_context=error_context[:1500],
        )
        items = self._load_json_list(self.proposals_path)
        items.append(asdict(prop))
        self._save_json_list(self.proposals_path, items)
        return {"ok": True, "proposal": asdict(prop)}

    def list_proposals(self, status: Optional[str] = None) -> List[Dict[str, object]]:
        items = self._load_json_list(self.proposals_path)
        if status:
            return [p for p in items if p.get("status") == status]
        return items

    def reject_proposal(self, proposal_id: str, reason: str = "Rejected by user") -> Dict[str, object]:
        items = self._load_json_list(self.proposals_path)
        for item in items:
            if item.get("id") == proposal_id:
                item["status"] = "rejected"
                item["result_note"] = reason[:200]
                item["updated_at"] = datetime.now(timezone.utc).isoformat()
                self._save_json_list(self.proposals_path, items)
                return {"ok": True, "proposal": item}
        return {"ok": False, "error": f"Proposal not found: {proposal_id}"}

    def approve_and_apply(
        self,
        proposal_id: str,
        *,
        confirmed: bool = False,
        patch_generator: Optional[Callable[[str, str], str]] = None,
        skill_code_generator: Optional[Callable[[str], str]] = None,
        test_command: Optional[List[str]] = None,
        repro_test_code: str = "",
    ) -> Dict[str, object]:
        """Verify and apply an approved proposal with a Time-Machine snapshot."""
        if not confirmed:
            return {
                "ok": False,
                "confirmation_required": True,
                "error": "Self-upgrade changes project files. Explicit confirmation is required.",
            }

        items = self._load_json_list(self.proposals_path)
        prop = next((p for p in items if p.get("id") == proposal_id), None)
        if prop is None:
            return {"ok": False, "error": f"Proposal not found: {proposal_id}"}
        if prop.get("status") == "applied":
            return {"ok": False, "error": f"Proposal {proposal_id} is already applied."}

        kind = str(prop.get("kind", "skill"))
        snap_id = ""

        if kind == "patch":
            target = Path(str(prop.get("target_file", ""))).resolve()
            if not self._is_within_base(target) or is_immutable_target(target, self.base_dir):
                prop["status"] = "failed"
                prop["result_note"] = "Blocked: invalid or immutable target file."
                prop["updated_at"] = datetime.now(timezone.utc).isoformat()
                self._save_json_list(self.proposals_path, items)
                return {"ok": False, "blocked": True, "error": prop["result_note"]}
            if target.exists():
                snap_id = self.time_machine.snapshot([target], label=f"evo-{proposal_id}") or ""
            effective_test_cmd = list(test_command) if test_command else None
            repro_path: Optional[Path] = None
            if repro_test_code.strip():
                repro_ok, repro_reason = validate_generated_code(repro_test_code).allowed, ""
                if not repro_ok:
                    repro_reason = "; ".join(validate_generated_code(repro_test_code).reasons)
                    prop["status"] = "failed"
                    prop["result_note"] = f"Repro test blocked by AST safety: {repro_reason}"
                    prop["updated_at"] = datetime.now(timezone.utc).isoformat()
                    self._save_json_list(self.proposals_path, items)
                    return {"ok": False, "proposal": prop, "note": prop["result_note"]}
                import subprocess as _sp
                import sys as _sys
                repro_path = self.sandbox_dir / f"repro_{proposal_id}.py"
                _atomic_write_text(repro_path, repro_test_code.strip() + "\n")
                pre = _sp.run([_sys.executable, "-B", str(repro_path)], capture_output=True, text=True, timeout=15)
                if pre.returncode == 0:
                    prop["status"] = "failed"
                    prop["result_note"] = "Test-first check aborted: repro test already passed before patch."
                    prop["updated_at"] = datetime.now(timezone.utc).isoformat()
                    self._save_json_list(self.proposals_path, items)
                    return {"ok": False, "proposal": prop, "note": prop["result_note"]}
            res = self.self_healer.attempt_heal(
                target_file=target,
                error_text=str(prop.get("error_context") or prop.get("goal") or ""),
                command=f"evolution:{proposal_id}",
                test_command=effective_test_cmd,
                patch_generator=patch_generator,
            )
            ok = bool(res.get("ok"))
            note = str(res.get("reason") or ("Patch verified and applied." if ok else "Patch failed verification."))
            if ok and repro_path is not None:
                import subprocess as _sp
                import sys as _sys
                post = _sp.run([_sys.executable, "-B", str(repro_path)], capture_output=True, text=True, timeout=15)
                if post.returncode != 0:
                    ok = False
                    note = "Post-patch repro test failed; rolled back to snapshot."
                    if snap_id:
                        self.time_machine.restore(snap_id)
                else:
                    note = "Patch verified by test-first repro (fail -> pass) and applied."
        else:
            slug = re.sub(r"[^a-z0-9]+", "_", str(prop.get("title", "draft_skill")).lower()).strip("_")[:40] or "draft_skill"
            draft_path = self.drafts_dir / f"evo_{slug}.py"
            if skill_code_generator is not None:
                raw_code = skill_code_generator(str(prop.get("goal", "")))
            else:
                resp = self.llm.generate(
                    f"Write a safe, minimal Python skill module for JARVIS.\n"
                    f"Goal: {prop.get('goal')}\n"
                    "Return ONLY Python code inside a ```python``` block. Include SKILL_META dict and run(action, params) function.",
                    system="You are JARVIS SkillEvolutionAgent. Write clean, safe, stdlib-only Python code.",
                    tier="pro",
                    use_cache=False,
                    task_type="coding",
                )
                raw_code = "" if resp.provider == "offline" else resp.text
            code = _strip_code_fences(raw_code)
            if not code:
                ok = False
                note = "No code generated (provider offline or empty output)."
            else:
                verdict = validate_generated_code(code)
                audit_reason = "; ".join(verdict.reasons)
                if not verdict.allowed:
                    ok = False
                    note = f"AST safety check blocked draft skill: {audit_reason}"
                else:
                    sandbox_file = self.sandbox_dir / f"evo_{slug}.py"
                    _atomic_write_text(sandbox_file, code + "\n")
                    try:
                        py_compile.compile(str(sandbox_file), doraise=True)
                        if draft_path.exists():
                            snap_id = self.time_machine.snapshot([draft_path], label=f"evo-{proposal_id}") or ""
                        _atomic_write_text(draft_path, code + "\n")
                        ok = True
                        note = f"Verified draft skill written to skills/drafts/{draft_path.name}"
                    except py_compile.PyCompileError as exc:
                        ok = False
                        note = f"Syntax verification failed: {exc}"

        prop["status"] = "applied" if ok else "failed"
        prop["snapshot_id"] = snap_id
        prop["result_note"] = note[:300]
        prop["updated_at"] = datetime.now(timezone.utc).isoformat()
        self._save_json_list(self.proposals_path, items)

        hist = self._load_json_list(self.history_path)
        hist.append({
            "ts": datetime.now(timezone.utc).isoformat(),
            "proposal_id": proposal_id,
            "kind": kind,
            "ok": ok,
            "snapshot_id": snap_id,
            "note": note[:300],
        })
        self._save_json_list(self.history_path, hist)
        audit_log(self.logs_dir, "evolution_applied" if ok else "evolution_failed", {"id": proposal_id, "ok": ok, "note": note[:160]})
        return {"ok": ok, "proposal": prop, "snapshot_id": snap_id, "note": note}

    def rollback_last(self) -> Dict[str, object]:
        """Restore the Time-Machine snapshot for the most recently applied upgrade."""
        hist = self._load_json_list(self.history_path)
        for entry in reversed(hist):
            if entry.get("ok") and entry.get("snapshot_id"):
                snap_id = str(entry["snapshot_id"])
                restore_res = self.time_machine.restore(snap_id)
                if restore_res.get("ok"):
                    items = self._load_json_list(self.proposals_path)
                    for p in items:
                        if p.get("id") == entry.get("proposal_id"):
                            p["status"] = "rolled_back"
                            p["updated_at"] = datetime.now(timezone.utc).isoformat()
                    self._save_json_list(self.proposals_path, items)
                return {"ok": bool(restore_res.get("ok")), "snapshot_id": snap_id, "restore": restore_res}
        return {"ok": False, "error": "No applied evolution snapshot available to roll back."}

    def history(self, limit: int = 20) -> List[Dict[str, object]]:
        return self._load_json_list(self.history_path)[-max(1, int(limit)):]
