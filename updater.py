"""Smart GitHub release-aware updater for JARVIS (supports semver + -releaseN tags)."""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Dict, Optional, Tuple

from config import BASE_DIR, load_version_info

DEFAULT_GITHUB_REPO = "rustmofficialwork-lab/Jarvis"
CURRENT_RELEASE_TAG = "v5.9.1-release19"


def parse_semver(tag: str) -> Tuple[int, ...]:
    cleaned = (tag or "").strip().lstrip("vV")
    nums = re.findall(r"\d+", cleaned)
    return tuple(int(n) for n in nums[:3]) if nums else (0, 0, 0)


def parse_release_version(tag: str) -> Tuple[int, int, int, int]:
    """Parse tags like 'v5.9.1-release19' or '5.9.1' into comparable (major, minor, patch, release_num)."""
    cleaned = (tag or "").strip().lstrip("vV")
    sem = parse_semver(cleaned)
    major = sem[0] if len(sem) > 0 else 0
    minor = sem[1] if len(sem) > 1 else 0
    patch = sem[2] if len(sem) > 2 else 0
    m_rel = re.search(r"release[\-_.]?(\d+)", cleaned, flags=re.IGNORECASE)
    rel_num = int(m_rel.group(1)) if m_rel else 0
    return (major, minor, patch, rel_num)


def check_for_update(
    repo: str = DEFAULT_GITHUB_REPO,
    current_version: Optional[str] = None,
    timeout: int = 8,
) -> Dict[str, object]:
    """Check GitHub releases API for a newer version/release tag without throwing."""
    repo_clean = (repo or DEFAULT_GITHUB_REPO).strip().strip("/")
    if not repo_clean or "/" not in repo_clean:
        return {"ok": False, "update_available": False, "reason": "no_repo_configured"}

    local_ver = (current_version or "").strip()
    if not local_ver:
        vinfo = load_version_info(BASE_DIR)
        local_ver = str(vinfo.get("release_tag") or CURRENT_RELEASE_TAG or vinfo.get("version", "5.9.1"))

    url = f"https://api.github.com/repos/{repo_clean}/releases/latest"
    req = urllib.request.Request(
        url,
        headers={"Accept": "application/vnd.github+json", "User-Agent": "JARVIS-v5.9.1-Updater"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        latest_tag = str(data.get("tag_name", "")).strip()
        is_newer = parse_release_version(latest_tag) > parse_release_version(local_ver)

        setup_url = ""
        launcher_url = ""
        for asset in data.get("assets") or []:
            if isinstance(asset, dict):
                aname = str(asset.get("name") or "").lower()
                aurl = str(asset.get("browser_download_url") or "")
                if aname == "jarvis-setup.exe":
                    setup_url = aurl
                elif aname == "jarvis-launcher.exe":
                    launcher_url = aurl

        return {
            "ok": True,
            "current_version": local_ver.lstrip("vV"),
            "latest_version": latest_tag.lstrip("vV") or local_ver.lstrip("vV"),
            "latest_tag": latest_tag,
            "update_available": is_newer,
            "release_url": str(data.get("html_url") or ""),
            "setup_exe_url": setup_url,
            "launcher_exe_url": launcher_url,
            "notes": str(data.get("body", ""))[:400],
        }
    except (urllib.error.URLError, json.JSONDecodeError, TimeoutError, OSError) as exc:
        return {"ok": False, "update_available": False, "reason": str(exc)}


if __name__ == "__main__":
    import os
    repo = os.environ.get("JARVIS_GITHUB_REPO", DEFAULT_GITHUB_REPO)
    print(json.dumps(check_for_update(repo), indent=2))
