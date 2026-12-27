"""Dynamic plugin/skill loader & verified self-upgrading skill synthesis engine."""
from __future__ import annotations

import importlib
import importlib.util
import inspect
import re
import shutil
import subprocess
import sys
import traceback
import types
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.safety import audit_log, check_self_edit_allowed


class SkillsLoader:
    """Discover, import, execute, and safely promote JARVIS skill modules."""
    def __init__(self, base_dir: Path, skills_dir: Path, drafts_dir: Path, logs_dir: Path):
        """Set skill, draft, and log directories and initialize module metadata."""
        self.base_dir = Path(base_dir)
        self.skills_dir = Path(skills_dir)
        self.drafts_dir = Path(drafts_dir)
        self.logs_dir = Path(logs_dir)
        self.skills_dir.mkdir(parents=True, exist_ok=True)
        self.drafts_dir.mkdir(parents=True, exist_ok=True)
        self.modules: Dict[str, types.ModuleType] = {}
        self.metadata: Dict[str, Dict[str, object]] = {}

    def load_all(self) -> List[str]:
        """Load each eligible Python skill file in deterministic filename order."""
        loaded: List[str] = []
        for path in sorted(self.skills_dir.glob("*.py")):
            if path.name.startswith("_"):
                continue
            name = path.stem
            if self.load_skill(name, path):
                loaded.append(name)
        return loaded

    def load_skill(self, name: str, path: Optional[Path] = None) -> bool:
        """Import one skill module and cache its declared metadata; return False on failure."""
        target = path or (self.skills_dir / f"{name}.py")
        if not target.exists():
            return False
        importlib.invalidate_caches()
        mod_name = f"jarvis_dynamic_skill_{name}"
        prev_mod = sys.modules.get(mod_name)
        spec = importlib.util.spec_from_file_location(mod_name, str(target))
        if not spec or not spec.loader:
            return False
        module = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = module
        try:
            spec.loader.exec_module(module)
            self.modules[name] = module
            desc = getattr(module, "SKILL_DESCRIPTION", (inspect.getdoc(module) or "").splitlines()[0] if inspect.getdoc(module) else "")
            actions = getattr(module, "SKILL_ACTIONS", [a for a in dir(module) if not a.startswith("_") and callable(getattr(module, a))])
            self.metadata[name] = {
                "name": name,
                "path": str(target),
                "description": desc,
                "actions": list(actions),
            }
            return True
        except Exception as exc:
            if prev_mod is not None:
                sys.modules[mod_name] = prev_mod
            else:
                sys.modules.pop(mod_name, None)
            audit_log(self.logs_dir, "skill_load_error", {"skill": name, "error": str(exc)})
            return False

    def execute(self, skill_name: str, action: str, params: Optional[Dict[str, object]] = None, context: Optional[Dict[str, object]] = None) -> Dict[str, object]:
        """Invoke a skill action and normalize its result or exception into a dictionary."""
        module = self.modules.get(skill_name)
        if not module:
            if not self.load_skill(skill_name):
                return {"ok": False, "error": f"Skill not found: {skill_name}"}
            module = self.modules[skill_name]

        fn: Optional[Callable[..., Any]] = getattr(module, action, None)
        if fn is None and hasattr(module, "run"):
            fn = getattr(module, "run")
            params = {"action": action, **(params or {})}
        if not callable(fn):
            return {"ok": False, "error": f"Action '{action}' not found in {skill_name}"}

        call_kwargs = dict(params or {})
        sig = inspect.signature(fn)
        if "context" in sig.parameters and context is not None:
            call_kwargs["context"] = context

        try:
            result = fn(**call_kwargs)
            if isinstance(result, dict):
                return result if "ok" in result else {"ok": True, **result}
            return {"ok": True, "output": str(result)}
        except Exception as exc:
            return {
                "ok": False,
                "error": str(exc),
                "skill": skill_name,
                "action": action,
                "exception": True,
                "traceback": traceback.format_exc()[:2500],
            }

    def list_skills(self) -> List[Dict[str, object]]:
        """Return metadata for the currently loaded skills."""
        return list(self.metadata.values())

    def synthesize_and_promote(
        self,
        skill_name: str,
        skill_code: str,
        test_code: str,
    ) -> Tuple[bool, str]:
        """Validate, sandbox-test, and promote a newly generated skill."""
        safe_name = re.sub(r"[^a-zA-Z0-9_]", "_", skill_name.lower()).strip("_")
        if not safe_name or not safe_name[0].isalpha():
            return False, "Invalid skill name"
        if not safe_name.endswith("_skill"):
            safe_name += "_skill"

        draft_path = self.drafts_dir / f"{safe_name}.py"
        draft_test = self.drafts_dir / f"test_{safe_name}.py"
        final_path = self.skills_dir / f"{safe_name}.py"

        # Skill synthesis creates new modules; never silently replace a working skill.
        if final_path.exists():
            return False, f"Skill already exists and was not overwritten: {safe_name}"

        ok, reasons = check_self_edit_allowed(final_path, skill_code, self.base_dir)
        if not ok:
            audit_log(self.logs_dir, "skill_synthesis_blocked", {"skill": safe_name, "reasons": reasons})
            return False, f"Safety check blocked skill: {'; '.join(reasons)}"

        ok_t, reasons_t = check_self_edit_allowed(draft_test, test_code, self.base_dir)
        if not ok_t:
            return False, f"Safety check blocked skill test: {'; '.join(reasons_t)}"

        draft_path.write_text(skill_code, encoding="utf-8")
        draft_test.write_text(test_code, encoding="utf-8")

        # Compile check + isolated unit test run
        comp = subprocess.run(
            [sys.executable, "-m", "py_compile", str(draft_path)],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if comp.returncode != 0:
            return False, f"Syntax check failed: {comp.stderr.strip()}"

        env_code = (
            f"import sys, unittest; sys.path.insert(0, {str(self.drafts_dir)!r}); "
            f"suite = unittest.defaultTestLoader.discover({str(self.drafts_dir)!r}, pattern='test_{safe_name}.py'); "
            f"res = unittest.TextTestRunner(verbosity=0).run(suite); "
            f"sys.exit(0 if res.wasSuccessful() and res.testsRun > 0 else 1)"
        )
        test_res = subprocess.run(
            [sys.executable, "-c", env_code],
            capture_output=True,
            text=True,
            timeout=25,
            check=False,
        )
        if test_res.returncode != 0:
            return False, f"Draft skill tests failed: {(test_res.stderr or test_res.stdout).strip()[:300]}"

        shutil.copy2(draft_path, final_path)
        loaded = self.load_skill(safe_name, final_path)
        if not loaded:
            final_path.unlink(missing_ok=True)
            return False, "Promoted skill failed to import"
        audit_log(self.logs_dir, "skill_promoted", {"skill": safe_name})
        return True, safe_name
