"""Dynamic plugin/skill loader & verified self-upgrading skill synthesis engine."""
from __future__ import annotations

import importlib
import importlib.util
import inspect
import json
import os
import re
import shutil
import subprocess
import sys
import traceback
import types
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.safety import audit_log, check_self_edit_allowed


def _coerce_param_value(value: Any, annotation: Any) -> Tuple[bool, Any, str]:
    """Safely coerce common scalar types guided by Python type annotations."""
    if value is None or annotation is inspect.Parameter.empty:
        return True, value, ""
    ann_name = annotation if isinstance(annotation, str) else getattr(annotation, "__name__", str(annotation))
    ann_low = ann_name.strip().lower()
    if ann_low in {"int", "builtins.int"} and not isinstance(value, bool):
        if isinstance(value, int):
            return True, value, ""
        try:
            return True, int(str(value).strip()), ""
        except (ValueError, TypeError):
            return False, value, f"expected int, got {type(value).__name__}"
    if ann_low in {"float", "builtins.float"} and not isinstance(value, bool):
        if isinstance(value, (int, float)):
            return True, float(value), ""
        try:
            return True, float(str(value).strip()), ""
        except (ValueError, TypeError):
            return False, value, f"expected float, got {type(value).__name__}"
    if ann_low in {"bool", "builtins.bool"}:
        if isinstance(value, bool):
            return True, value, ""
        if isinstance(value, str):
            low = value.strip().lower()
            if low in {"true", "1", "yes", "on"}:
                return True, True, ""
            if low in {"false", "0", "no", "off"}:
                return True, False, ""
        return False, value, f"expected bool, got {type(value).__name__}"
    if ann_low in {"str", "builtins.str"} and not isinstance(value, str):
        if isinstance(value, (int, float, bool)):
            return True, str(value), ""
    return True, value, ""


def _extract_action_schema(fn: Callable[..., Any]) -> Dict[str, object]:
    """Build a compact parameter schema from a Python callable's signature."""
    sig = inspect.signature(fn)
    params_schema: Dict[str, Dict[str, object]] = {}
    required: List[str] = []
    accepts_kwargs = False
    for pname, param in sig.parameters.items():
        if pname == "context":
            continue
        if param.kind == inspect.Parameter.VAR_KEYWORD:
            accepts_kwargs = True
            continue
        if param.kind == inspect.Parameter.VAR_POSITIONAL:
            continue
        ann = param.annotation
        type_name = (
            "any"
            if ann is inspect.Parameter.empty
            else (ann if isinstance(ann, str) else getattr(ann, "__name__", str(ann)))
        )
        has_default = param.default is not inspect.Parameter.empty
        if not has_default:
            required.append(pname)
        params_schema[pname] = {
            "type": type_name,
            "required": not has_default,
        }
    return {
        "parameters": params_schema,
        "required": required,
        "accepts_kwargs": accepts_kwargs,
        "doc": (inspect.getdoc(fn) or "").splitlines()[0] if inspect.getdoc(fn) else "",
    }


class SkillsLoader:
    """Discover, import, manage state, validate, execute, and safely promote JARVIS skill modules."""
    def __init__(
        self,
        base_dir: Path,
        skills_dir: Path,
        drafts_dir: Path,
        logs_dir: Path,
        state_path: Optional[Path] = None,
    ):
        """Set skill, draft, log, and state paths and initialize module metadata."""
        self.base_dir = Path(base_dir)
        self.skills_dir = Path(skills_dir)
        self.drafts_dir = Path(drafts_dir)
        self.logs_dir = Path(logs_dir)
        self.state_path = Path(state_path) if state_path else (self.base_dir / "data" / "skills_state.json")
        self.skills_dir.mkdir(parents=True, exist_ok=True)
        self.drafts_dir.mkdir(parents=True, exist_ok=True)
        self.modules: Dict[str, types.ModuleType] = {}
        self.metadata: Dict[str, Dict[str, object]] = {}
        self._disabled_skills: set[str] = self._load_disabled_state()

    def _load_disabled_state(self) -> set[str]:
        if not self.state_path.exists():
            return set()
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("disabled"), list):
                return {str(name).strip() for name in raw["disabled"] if str(name).strip()}
        except (OSError, json.JSONDecodeError):
            pass
        return set()

    def _save_disabled_state(self) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_suffix(".tmp")
            payload = {"disabled": sorted(self._disabled_skills)}
            tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.state_path)
        except OSError:
            pass

    def is_skill_enabled(self, name: str) -> bool:
        return name not in self._disabled_skills

    def enable_skill(self, name: str) -> Dict[str, object]:
        clean = (name or "").strip()
        if clean not in self.metadata and not (self.skills_dir / f"{clean}.py").exists():
            return {"ok": False, "error": f"Skill not found: {clean}"}
        self._disabled_skills.discard(clean)
        self._save_disabled_state()
        if clean in self.metadata:
            self.metadata[clean]["enabled"] = True
            self.metadata[clean]["available"] = clean in self.modules
        elif not self.load_skill(clean):
            return {"ok": False, "error": f"Skill '{clean}' failed to load."}
        return {"ok": True, "skill": clean, "enabled": True}

    def disable_skill(self, name: str) -> Dict[str, object]:
        clean = (name or "").strip()
        if clean not in self.metadata and not (self.skills_dir / f"{clean}.py").exists():
            return {"ok": False, "error": f"Skill not found: {clean}"}
        self._disabled_skills.add(clean)
        self._save_disabled_state()
        if clean in self.metadata:
            self.metadata[clean]["enabled"] = False
            self.metadata[clean]["available"] = False
        return {"ok": True, "skill": clean, "enabled": False}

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
        """Import one skill module and cache its declared metadata and action schemas."""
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
            actions = list(getattr(module, "SKILL_ACTIONS", [a for a in dir(module) if not a.startswith("_") and callable(getattr(module, a))]))
            action_schemas: Dict[str, Dict[str, object]] = {}
            for act in actions:
                fn = getattr(module, act, None)
                if callable(fn):
                    try:
                        action_schemas[str(act)] = _extract_action_schema(fn)
                    except (TypeError, ValueError):
                        pass
            enabled = self.is_skill_enabled(name)
            self.metadata[name] = {
                "name": name,
                "path": str(target),
                "description": desc,
                "actions": actions,
                "action_schemas": action_schemas,
                "installed": True,
                "enabled": enabled,
                "available": enabled,
            }
            return True
        except Exception as exc:
            if prev_mod is not None:
                sys.modules[mod_name] = prev_mod
            else:
                sys.modules.pop(mod_name, None)
            audit_log(self.logs_dir, "skill_load_error", {"skill": name, "error": str(exc)})
            return False

    def get_action_schema(self, skill_name: str, action: str) -> Optional[Dict[str, object]]:
        meta = self.metadata.get(skill_name)
        if not meta:
            return None
        schemas = meta.get("action_schemas")
        if isinstance(schemas, dict):
            return schemas.get(action)
        return None

    def search_skills(self, query: str, include_disabled: bool = False) -> List[Dict[str, object]]:
        """Progressive local discovery of skills matching query tokens."""
        tokens = {w for w in re.findall(r"[a-zA-Z0-9_]+", (query or "").lower()) if len(w) > 1}
        results: List[Tuple[int, Dict[str, object]]] = []
        for meta in self.metadata.values():
            if not include_disabled and not meta.get("enabled", True):
                continue
            if not tokens:
                results.append((1, meta))
                continue
            hay = " ".join(
                [
                    str(meta.get("name", "")),
                    str(meta.get("description", "")),
                    " ".join(str(a) for a in (meta.get("actions") or [])),
                ]
            ).lower()
            score = sum(1 for tok in tokens if tok in hay)
            if score > 0:
                results.append((score, meta))
        results.sort(key=lambda item: (-item[0], str(item[1].get("name", ""))))
        return [item for _, item in results]

    def execute(self, skill_name: str, action: str, params: Optional[Dict[str, object]] = None, context: Optional[Dict[str, object]] = None) -> Dict[str, object]:
        """Validate state/arguments, invoke a skill action, and normalize its result."""
        if not self.is_skill_enabled(skill_name):
            return {
                "ok": False,
                "disabled": True,
                "skill": skill_name,
                "action": action,
                "error": f"Skill '{skill_name}' is currently disabled.",
            }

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

        raw_kwargs = dict(params or {})
        sig = inspect.signature(fn)
        accepts_kwargs = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())

        call_kwargs: Dict[str, Any] = {}
        for pname, pval in raw_kwargs.items():
            if pname in sig.parameters:
                ok_c, coerced, err_msg = _coerce_param_value(pval, sig.parameters[pname].annotation)
                if not ok_c:
                    return {
                        "ok": False,
                        "validation_error": True,
                        "skill": skill_name,
                        "action": action,
                        "error": f"Invalid argument '{pname}' for {skill_name}.{action}: {err_msg}",
                    }
                call_kwargs[pname] = coerced
            elif accepts_kwargs:
                call_kwargs[pname] = pval

        if "context" in sig.parameters and context is not None:
            call_kwargs["context"] = context

        missing = [
            pname
            for pname, p in sig.parameters.items()
            if pname != "context"
            and p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
            and p.default is inspect.Parameter.empty
            and pname not in call_kwargs
        ]
        if missing:
            return {
                "ok": False,
                "validation_error": True,
                "skill": skill_name,
                "action": action,
                "error": f"Missing required argument(s) for {skill_name}.{action}: {', '.join(missing)}",
            }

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

    def list_skills(self, include_disabled: bool = True) -> List[Dict[str, object]]:
        """Return metadata for the currently loaded skills."""
        if include_disabled:
            return list(self.metadata.values())
        return [m for m in self.metadata.values() if m.get("enabled", True)]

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

        sub_kwargs: Dict[str, object] = {
            "stdin": subprocess.DEVNULL,
            "capture_output": True,
            "text": True,
            "check": False,
        }
        if os.name == "nt":
            sub_kwargs["creationflags"] = 0x08000000
        # Compile check + isolated unit test run
        comp = subprocess.run(
            [sys.executable, "-m", "py_compile", str(draft_path)],
            timeout=15,
            **sub_kwargs,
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
            timeout=25,
            **sub_kwargs,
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
