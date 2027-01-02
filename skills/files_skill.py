"""Safe file operations with Time-Machine undo snapshots."""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Dict, List, Optional

SKILL_DESCRIPTION = "Search, find, open, read, organize folder by extension, and safe file management."
SKILL_ACTIONS = ["list_dir", "read_file", "organize_folder", "search_files", "find_user_file", "open_latest_download"]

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


def _open_local_path(target: Path) -> bool:
    import os
    import subprocess
    import sys
    try:
        if os.name == "nt":
            os.startfile(str(target))  # type: ignore[attr-defined]
            return True
        opener = "open" if sys.platform == "darwin" else "xdg-open"
        if shutil.which(opener):
            subprocess.Popen([opener, str(target)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
    except Exception:
        return False
    return False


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


def find_user_file(
    query: str,
    open_file: bool = False,
    roots: Optional[List[str]] = None,
) -> Dict[str, object]:
    """Fast bounded search across Desktop, Downloads, and Documents sorted by most recent."""
    clean_q = (query or "").strip(" ?!.,।").lower()
    if not clean_q:
        return {"ok": False, "error": "Kya file dhoondni hai Boss?"}
    tokens = [t for t in clean_q.split() if len(t) >= 2]
    search_dirs = [Path(r).expanduser().resolve() for r in roots] if roots else [
        Path.home() / "Desktop",
        Path.home() / "Downloads",
        Path.home() / "Documents",
    ]
    found: List[tuple[float, Path]] = []
    scanned = 0
    for base in search_dirs:
        if not base.exists() or not base.is_dir():
            continue
        for item in base.rglob("*"):
            scanned += 1
            if scanned > 4000:
                break
            try:
                if not item.is_file():
                    continue
                name_low = item.name.lower()
                if clean_q in name_low or (tokens and all(tok in name_low for tok in tokens)):
                    found.append((item.stat().st_mtime, item))
                    if len(found) >= 15:
                        break
            except OSError:
                continue
        if scanned > 4000:
            break
    if not found:
        return {"ok": False, "matches": [], "error": f"'{query}' naam ki koi file Desktop/Downloads/Documents me nahi mili Boss."}
    found.sort(key=lambda pair: pair[0], reverse=True)
    matches = [str(p) for _, p in found[:10]]
    top = found[0][1]
    if open_file:
        opened = _open_local_path(top)
        msg = f"Mil gayi Boss — '{top.name}' open kar di." if opened else f"File mil gayi: {top}"
        return {"ok": True, "path": str(top), "matches": matches, "opened": opened, "output": msg}
    preview = ", ".join(p.name for _, p in found[:3])
    return {
        "ok": True,
        "path": str(top),
        "matches": matches,
        "output": f"{len(found)} file(s) mili Boss. Sabse recent: {top.name} ({top.parent.name}). Matches: {preview}",
    }


def open_latest_download(downloads_dir: Optional[str] = None) -> Dict[str, object]:
    """Find and open the most recently downloaded file in ~/Downloads."""
    target_dir = Path(downloads_dir).expanduser().resolve() if downloads_dir else (Path.home() / "Downloads")
    if not target_dir.exists() or not target_dir.is_dir():
        return {"ok": False, "error": f"Downloads folder nahi mila: {target_dir}"}
    files: List[tuple[float, Path]] = []
    for item in target_dir.iterdir():
        try:
            if item.is_file() and not item.name.startswith(".") and not item.name.endswith((".crdownload", ".part", ".tmp")):
                files.append((item.stat().st_mtime, item))
        except OSError:
            continue
    if not files:
        return {"ok": False, "error": "Downloads folder khali hai Boss."}
    files.sort(key=lambda pair: pair[0], reverse=True)
    latest = files[0][1]
    opened = _open_local_path(latest)
    return {
        "ok": True,
        "path": str(latest),
        "opened": opened,
        "output": f"Latest download '{latest.name}' open kar di Boss." if opened else f"Latest download hai: {latest}",
    }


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
