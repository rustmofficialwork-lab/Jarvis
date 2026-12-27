"""Instant Time-Machine: lightweight snapshot & rollback engine."""
from __future__ import annotations

import json
import shutil
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional


class TimeMachine:
    """Captures file/directory snapshots before edits or destructive actions."""

    def __init__(self, snapshots_dir: Path, max_snapshots: int = 40):
        self.snapshots_dir = Path(snapshots_dir).resolve()
        self.snapshots_dir.mkdir(parents=True, exist_ok=True)
        self.manifest_path = self.snapshots_dir / "manifest.json"
        self.max_snapshots = max(5, max_snapshots)
        self._lock = threading.RLock()
        self._ensure_manifest()

    def _ensure_manifest(self) -> None:
        with self._lock:
            if not self.manifest_path.exists():
                self._save_manifest([])

    def _load_manifest(self) -> List[Dict[str, object]]:
        try:
            data = json.loads(self.manifest_path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (OSError, json.JSONDecodeError):
            return []

    def _save_manifest(self, items: List[Dict[str, object]]) -> None:
        self.snapshots_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.manifest_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.manifest_path)

    def _ignore_self(self, current_dir: str, names: List[str]) -> set[str]:
        ignored: set[str] = set()
        cur = Path(current_dir).resolve()
        for name in names:
            try:
                if (cur / name).resolve() == self.snapshots_dir:
                    ignored.add(name)
            except OSError:
                continue
        return ignored

    def snapshot(self, targets: List[Path], label: str) -> Optional[str]:
        """Snapshot one or more existing files/directories before modifying them."""
        with self._lock:
            snap_id = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]
            snap_folder = self.snapshots_dir / snap_id
            snap_folder.mkdir(parents=True, exist_ok=True)
            entries: List[Dict[str, str]] = []

            for idx, raw_target in enumerate(targets):
                target = Path(raw_target).resolve()
                if not target.exists():
                    entries.append({"original": str(target), "stored": "", "kind": "missing"})
                    continue
                stored_name = f"item_{idx}_{target.name}"
                dest = snap_folder / stored_name
                try:
                    if target.is_dir():
                        shutil.copytree(target, dest, ignore=self._ignore_self)
                        kind = "dir"
                    else:
                        shutil.copy2(target, dest)
                        kind = "file"
                    entries.append({"original": str(target), "stored": stored_name, "kind": kind})
                except OSError:
                    continue

            if not entries:
                shutil.rmtree(snap_folder, ignore_errors=True)
                return None

            manifest = self._load_manifest()
            manifest.append(
                {
                    "id": snap_id,
                    "label": label,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "entries": entries,
                    "restored": False,
                }
            )
            while len(manifest) > self.max_snapshots:
                old = manifest.pop(0)
                old_dir = self.snapshots_dir / str(old.get("id", ""))
                shutil.rmtree(old_dir, ignore_errors=True)
            self._save_manifest(manifest)
            return snap_id

    def list_snapshots(self, limit: int = 15) -> List[Dict[str, object]]:
        with self._lock:
            items = self._load_manifest()
            return list(reversed(items[-limit:]))

    def restore(self, snap_id: str) -> Dict[str, object]:
        with self._lock:
            manifest = self._load_manifest()
            target_rec = next((m for m in manifest if m.get("id") == snap_id), None)
            if not target_rec:
                return {"ok": False, "error": f"Snapshot not found: {snap_id}"}

            snap_folder = self.snapshots_dir / snap_id
            restored_paths: List[str] = []
            errors: List[str] = []

            for entry in target_rec.get("entries", []):
                if not isinstance(entry, dict) or "original" not in entry or "kind" not in entry:
                    errors.append("Malformed snapshot entry")
                    continue
                original = Path(str(entry["original"]))
                kind = str(entry["kind"])
                stored_name = str(entry.get("stored") or "")
                stored = snap_folder / stored_name if stored_name else None
                try:
                    if kind == "missing":
                        if original.exists():
                            if original.is_dir():
                                shutil.rmtree(original)
                            else:
                                original.unlink(missing_ok=True)
                            restored_paths.append(f"removed {original.name}")
                    elif kind == "file" and stored and stored.exists():
                        original.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(stored, original)
                        restored_paths.append(str(original))
                    elif kind == "dir" and stored and stored.exists():
                        if original.exists():
                            shutil.rmtree(original)
                        shutil.copytree(stored, original)
                        restored_paths.append(str(original))
                    else:
                        errors.append(f"Missing backup item for {original}")
                except OSError as exc:
                    errors.append(f"{original}: {exc}")

            if not errors:
                target_rec["restored"] = True
                self._save_manifest(manifest)
            return {
                "ok": len(errors) == 0,
                "id": snap_id,
                "label": target_rec.get("label", ""),
                "restored_paths": restored_paths,
                "errors": errors,
            }

    def undo_last_action(self) -> Dict[str, object]:
        """Restore the most recent un-restored snapshot."""
        with self._lock:
            manifest = self._load_manifest()
            for rec in reversed(manifest):
                if not rec.get("restored"):
                    return self.restore(str(rec["id"]))
            return {"ok": False, "error": "No actions available to undo."}
