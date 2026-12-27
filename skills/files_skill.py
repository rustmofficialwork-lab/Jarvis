"""Safe file operations with Time-Machine undo snapshots."""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Dict, List, Optional

SKILL_DESCRIPTION = "Search, read, organize folder by extension, and safe file management."
SKILL_ACTIONS = ["list_dir", "read_file", "organize_folder", "search_files"]

_KNOWN_USER_FOLDERS: Dict[str, str] = {
    "downloads": "Downloads",
    "download": "Downloads",
    "desktop": "Desktop",
    "documents": "Documents",
    "docs": "Documents",
    "pictures": "Pictures",
    "music": "Music",
    "videos": "Videos",
}


def _resolve_folder_path(path: str) -> Path:
    raw = (path or ".").strip()
    candidate = Path(raw).expanduser().resolve()
    if candidate.exists():
        return candidate
    alias = _KNOWN_USER_FOLDERS.get(raw.lower())
    if alias:
        home_target = (Path.home() / alias).resolve()
        if home_target.exists():
            return home_target
        return home_target
    return candidate


def list_dir(path: str = ".") -> Dict[str, object]:
    p = _resolve_folder_path(path)
    if not p.exists() or not p.is_dir():
        return {"ok": False, "error": f"Directory not found: {p}"}
    entries = sorted(e.name + ("/" if e.is_dir() else "") for e in p.iterdir())[:60]
    return {"ok": True, "items": entries, "output": f"{len(entries)} item(s) in {p}: " + ", ".join(entries[:15])}


def read_file(path: str, max_chars: int = 2000) -> Dict[str, object]:
    p = Path(path).expanduser().resolve()
    if not p.exists() or not p.is_file():
        return {"ok": False, "error": f"File not found: {p}"}
    limit = max(1, min(100_000, int(max_chars)))
    text = p.read_text(encoding="utf-8", errors="ignore")[:limit]
    return {"ok": True, "output": text}


def search_files(root: str, query: str) -> Dict[str, object]:
    base = _resolve_folder_path(root)
    if not base.exists():
        return {"ok": False, "error": f"Path not found: {base}"}
    q = query.lower()
    hits: List[str] = []
    for item in base.rglob("*"):
        if q in item.name.lower():
            hits.append(str(item))
            if len(hits) >= 25:
                break
    return {"ok": True, "matches": hits, "output": f"Found {len(hits)} match(es)."}


def organize_folder(path: str, context: Optional[Dict[str, object]] = None) -> Dict[str, object]:
    target = _resolve_folder_path(path)
    if not target.exists() or not target.is_dir():
        return {"ok": False, "error": f"Folder not found: {target}"}
    time_machine = context.get("time_machine") if context else None
    if time_machine is None:
        return {"ok": False, "error": "Time-Machine backup is unavailable; no files were moved."}
    snapshot_id = time_machine.snapshot([target], label=f"organize_{target.name}")
    if not snapshot_id:
        return {"ok": False, "error": "Could not create a Time-Machine backup; no files were moved."}

    moved = 0
    for item in list(target.iterdir()):
        if not item.is_file() or item.name.startswith("."):
            continue
        ext = item.suffix.lower().lstrip(".") or "misc"
        dest_dir = target / ext.upper()
        dest_dir.mkdir(exist_ok=True)
        dest = dest_dir / item.name
        if not dest.exists():
            shutil.move(str(item), str(dest))
            moved += 1
    return {
        "ok": True,
        "moved": moved,
        "snapshot_id": snapshot_id,
        "output": f"Organized {moved} file(s) inside {target} (snapshot {snapshot_id} saved for undo).",
    }
