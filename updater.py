"""Optional backup-safe GitHub updater for JARVIS v5.1."""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Dict, Optional, Tuple

from config import BASE_DIR, load_version_info


def parse_semver(tag: str) -> Tuple[int, ...]:
    cleaned = tag.strip().lstrip("vV")
    nums = re.findall(r"\d+", cleaned)
    return tuple(int(n) for n in nums[:3]) if nums else (0, 0, 0)


def check_for_update(repo: str, current_version: Optional[str] = None, timeout: int = 8) -> Dict[str, object]:
    """Check GitHub releases API for a newer version without throwing."""
    repo = repo.strip().strip("/")
    if not repo or "/" not in repo:
        return {"ok": False, "update_available": False, "reason": "no_repo_configured"}

    local_ver = current_version or load_version_info(BASE_DIR).get("version", "5.9.1")
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    req = urllib.request.Request(
        url,
        headers={"Accept": "application/vnd.github+json", "User-Agent": "JARVIS-v5.9.1-Updater"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        latest_tag = str(data.get("tag_name", "")).strip()
        is_newer = parse_semver(latest_tag) > parse_semver(local_ver)
        return {
            "ok": True,
            "current_version": local_ver,
            "latest_version": latest_tag.lstrip("vV") or local_ver,
            "update_available": is_newer,
            "release_url": data.get("html_url", ""),
            "notes": str(data.get("body", ""))[:400],
        }
    except (urllib.error.URLError, json.JSONDecodeError, TimeoutError, OSError) as exc:
        return {"ok": False, "update_available": False, "reason": str(exc)}


if __name__ == "__main__":
    import os
    repo = os.environ.get("JARVIS_GITHUB_REPO", "")
    print(json.dumps(check_for_update(repo), indent=2))
