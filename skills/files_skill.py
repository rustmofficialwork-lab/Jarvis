"""Safe file operations with Time-Machine undo snapshots."""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Dict, List, Optional

SKILL_DESCRIPTION = "Search, find, open, read, summarize PDF/DOCX/CSV documents, and smartly organize folders with Time-Machine undo."
SKILL_ACTIONS = [
    "list_dir",
    "read_file",
    "summarize_document",
    "organize_folder",
    "smart_organize_folder",
    "search_files",
    "find_user_file",
    "open_latest_download",
]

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


_SMART_CATEGORIES: Dict[str, tuple[str, ...]] = {
    "Images": ("png", "jpg", "jpeg", "webp", "gif", "bmp", "svg", "ico", "heic"),
    "PDFs": ("pdf",),
    "Documents": ("doc", "docx", "txt", "md", "rtf", "odt", "xls", "xlsx", "csv", "ppt", "pptx"),
    "Videos": ("mp4", "mkv", "mov", "avi", "webm", "wmv"),
    "Audio": ("mp3", "wav", "m4a", "flac", "ogg", "aac"),
    "Archives": ("zip", "rar", "7z", "tar", "gz"),
    "Installers": ("exe", "msi", "msix", "dmg", "deb"),
    "Code": ("py", "js", "ts", "tsx", "jsx", "html", "css", "json", "yaml", "yml", "sql", "sh", "ps1"),
}


def _category_for_ext(ext: str) -> str:
    clean = (ext or "").lower().lstrip(".")
    for cat, exts in _SMART_CATEGORIES.items():
        if clean in exts:
            return cat
    return "Other"


def extract_document_text(path: str, max_chars: int = 8000) -> Dict[str, object]:
    """Extract clean readable text from TXT, MD, CSV, JSON, DOCX (stdlib XML), or PDF files."""
    p = Path(path).expanduser().resolve()
    if not p.exists() or not p.is_file():
        return {"ok": False, "error": f"Document nahi mila: {p}"}
    ext = p.suffix.lower()
    limit = max(200, min(50_000, int(max_chars)))
    try:
        if ext == ".docx":
            import xml.etree.ElementTree as ET
            import zipfile

            with zipfile.ZipFile(p, "r") as zf:
                xml_bytes = zf.read("word/document.xml")
            root = ET.fromstring(xml_bytes)
            texts = [el.text for el in root.iter() if el.tag.endswith("}t") and el.text]
            body = " ".join(texts)
            return {"ok": True, "path": str(p), "text": body[:limit], "output": body[:limit]}

        if ext == ".pdf":
            body = ""
            for mod_name in ("pypdf", "PyPDF2"):
                try:
                    mod = __import__(mod_name)
                    reader = mod.PdfReader(str(p))
                    chunks = [page.extract_text() or "" for page in reader.pages[:25]]
                    body = "\n".join(c.strip() for c in chunks if c.strip())
                    if body:
                        break
                except Exception:
                    continue
            if not body:
                try:
                    import fitz  # type: ignore
                    with fitz.open(str(p)) as doc:
                        body = "\n".join(doc[i].get_text() for i in range(min(25, len(doc))))
                except Exception:
                    pass
            if not body:
                # Lightweight ASCII text extraction fallback for uncompressed PDF streams
                import re
                raw = p.read_bytes().decode("latin-1", errors="ignore")
                parts = re.findall(r"\(([A-Za-z0-9 ,.;:!?@#%&'\"/_-]{4,})\)", raw)
                body = " ".join(parts)
            if not body.strip():
                return {"ok": False, "error": "PDF se text extract nahi ho paya (scanned image PDF ya pypdf missing)."}
            return {"ok": True, "path": str(p), "text": body[:limit], "output": body[:limit]}

        body = p.read_text(encoding="utf-8", errors="ignore")
        return {"ok": True, "path": str(p), "text": body[:limit], "output": body[:limit]}
    except Exception as exc:
        return {"ok": False, "error": f"Document read fail hua: {exc}"}


def summarize_document(
    path: str = "",
    question: str = "",
    context: Optional[Dict[str, object]] = None,
) -> Dict[str, object]:
    """Read a PDF/DOCX/CSV/text document and summarize key points or answer a question."""
    target_path = (path or "").strip()
    ctx = context or {}
    if not target_path:
        # Fallback to latest file from PersonalMemoryGraph
        mg = ctx.get("memory_graph")
        if mg is not None and hasattr(mg, "get_latest_by_kind"):
            rec = mg.get_latest_by_kind("file")
            if rec and rec.get("name"):
                target_path = str(rec["name"])
    if not target_path:
        return {"ok": False, "error": "Kis document ko summarize karna hai? File ka naam ya path bataiye."}

    extracted = extract_document_text(target_path, max_chars=9000)
    if not extracted.get("ok"):
        # Try locating by filename in Desktop/Downloads/Documents
        found = find_user_file(target_path, open_file=False)
        if found.get("ok") and found.get("path"):
            extracted = extract_document_text(str(found["path"]), max_chars=9000)
    if not extracted.get("ok"):
        return extracted

    doc_text = str(extracted.get("text") or "").strip()
    doc_path = Path(str(extracted.get("path") or target_path))
    llm = ctx.get("llm")
    if llm is not None and hasattr(llm, "generate"):
        try:
            task_prompt = (
                f"Answer this question strictly from the document '{doc_path.name}': {question}\n\n{doc_text[:6500]}"
                if (question or "").strip()
                else f"Give the 5 most important, clear takeaways from '{doc_path.name}' in crisp Hinglish/English:\n\n{doc_text[:6500]}"
            )
            resp = llm.generate(
                task_prompt,
                system="You are JARVIS Document Analyst. Be accurate, crisp, and human-friendly.",
                tier="fast",
                task_type="research",
            )
            if getattr(resp, "provider", "offline") != "offline" and len(str(resp.text or "").strip()) >= 15:
                return {"ok": True, "path": str(doc_path), "output": str(resp.text).strip()}
        except Exception:
            pass

    preview = " ".join(doc_text.split())[:420]
    return {
        "ok": True,
        "path": str(doc_path),
        "output": f"Document '{doc_path.name}' summary (offline preview): {preview}",
    }


def smart_organize_folder(path: str = "Downloads", context: Optional[Dict[str, object]] = None) -> Dict[str, object]:
    """Organize a folder into clean human categories (Images, PDFs, Documents, Videos, etc.) with Time-Machine undo."""
    target = _resolve_folder_path(path or "Downloads")
    if not target.exists() or not target.is_dir():
        return {"ok": False, "error": f"Folder nahi mila: {target}"}
    time_machine = context.get("time_machine") if context else None
    if time_machine is None:
        return {"ok": False, "error": "Time-Machine backup unavailable; safety ke liye koi file move nahi ki."}
    snapshot_id = time_machine.snapshot([target], label=f"smart_organize_{target.name}")
    if not snapshot_id:
        return {"ok": False, "error": "Time-Machine snapshot create nahi ho paya; koi file move nahi ki."}

    moved = 0
    counts: Dict[str, int] = {}
    for item in list(target.iterdir()):
        if not item.is_file() or item.name.startswith("."):
            continue
        cat = _category_for_ext(item.suffix)
        dest_dir = target / cat
        dest_dir.mkdir(exist_ok=True)
        dest = dest_dir / item.name
        if not dest.exists():
            shutil.move(str(item), str(dest))
            moved += 1
            counts[cat] = counts.get(cat, 0) + 1
    breakdown = ", ".join(f"{k}: {v}" for k, v in sorted(counts.items())) or "already clean"
    return {
        "ok": True,
        "moved": moved,
        "categories": counts,
        "snapshot_id": snapshot_id,
        "output": f"{target.name} folder smartly organize kar diya Boss ({moved} files — {breakdown}). Undo ke liye snapshot {snapshot_id} saved hai.",
    }
