"""Automated & on-demand user data backup/restore with SHA-256 verification."""
from __future__ import annotations

import hashlib
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


class BackupManager:
    """Create, list, verify, and prune zip backups of JARVIS user data."""

    def __init__(self, base_dir: Path, backups_dir: Path | None = None):
        self.base_dir = Path(base_dir).resolve()
        self.backups_dir = Path(backups_dir).resolve() if backups_dir else (self.base_dir / "snapshots" / "backups")

    def create_backup(self, include_env: bool = False, keep_last: int = 10) -> Dict[str, object]:
        """Back up `data/` and `knowledge/` (excluding secrets unless opted in)."""
        self.backups_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        archive_path = self.backups_dir / f"jarvis_backup_{ts}.zip"
        manifest: Dict[str, str] = {}
        files_added = 0

        targets: List[Path] = [
            self.base_dir / "data",
            self.base_dir / "knowledge",
        ]
        try:
            with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for folder in targets:
                    if not folder.exists():
                        continue
                    for item in sorted(folder.rglob("*")):
                        if not item.is_file():
                            continue
                        if item.name in {".vault.json", "device_bridge.token"} and not include_env:
                            continue
                        rel = item.relative_to(self.base_dir).as_posix()
                        zf.write(item, arcname=rel)
                        manifest[rel] = _sha256_file(item)
                        files_added += 1
                if include_env:
                    env_file = self.base_dir / ".env"
                    if env_file.is_file():
                        zf.write(env_file, arcname=".env")
                        manifest[".env"] = _sha256_file(env_file)
                        files_added += 1
                zf.writestr(
                    "backup_manifest.json",
                    json.dumps(
                        {
                            "created_at": datetime.now(timezone.utc).isoformat(),
                            "include_env": include_env,
                            "file_count": files_added,
                            "sha256": manifest,
                        },
                        indent=2,
                    ),
                )
        except OSError as exc:
            archive_path.unlink(missing_ok=True)
            return {"ok": False, "error": f"Backup failed: {exc}"}

        pruned = self.prune_backups(keep_last=keep_last)
        return {
            "ok": True,
            "path": str(archive_path),
            "files": files_added,
            "size_bytes": archive_path.stat().st_size if archive_path.exists() else 0,
            "pruned": pruned,
        }

    def list_backups(self) -> List[Dict[str, object]]:
        """List existing backups sorted newest first."""
        if not self.backups_dir.exists():
            return []
        items: List[Dict[str, object]] = []
        for p in sorted(self.backups_dir.glob("jarvis_backup_*.zip"), reverse=True):
            try:
                st = p.stat()
                items.append({
                    "name": p.name,
                    "path": str(p),
                    "size_bytes": st.st_size,
                    "modified": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
                })
            except OSError:
                continue
        return items

    def verify_backup(self, archive_path: Path) -> Dict[str, object]:
        """Verify zip integrity and manifest SHA-256 hashes."""
        p = Path(archive_path)
        if not p.is_file():
            return {"ok": False, "error": "Backup archive not found."}
        try:
            with zipfile.ZipFile(p, "r") as zf:
                bad = zf.testzip()
                if bad is not None:
                    return {"ok": False, "error": f"Corrupt member in archive: {bad}"}
                manifest = json.loads(zf.read("backup_manifest.json").decode("utf-8"))
                hashes = manifest.get("sha256") or {}
                for rel, expected in hashes.items():
                    data = zf.read(rel)
                    actual = hashlib.sha256(data).hexdigest()
                    if actual != expected:
                        return {"ok": False, "error": f"Checksum mismatch for {rel}"}
                return {"ok": True, "files_verified": len(hashes)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def prune_backups(self, keep_last: int = 10) -> int:
        """Delete old backups beyond keep_last and return the count removed."""
        if keep_last < 1 or not self.backups_dir.exists():
            return 0
        all_files = sorted(self.backups_dir.glob("jarvis_backup_*.zip"), reverse=True)
        removed = 0
        for old in all_files[keep_last:]:
            try:
                old.unlink()
                removed += 1
            except OSError:
                pass
        return removed
