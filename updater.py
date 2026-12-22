import json
import os
import py_compile
import shutil
import subprocess
import sys
import tempfile
import urllib.request

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
VER_FILE = os.path.join(BASE_DIR, "version.json")

def _parse_ver(v: str):
    return tuple(int(x) for x in v.strip().lstrip("v").split(".") if x.isdigit())


def _safe_update_target(fname: str) -> str:
    """Resolve a manifest path and reject absolute paths or traversal."""
    if not isinstance(fname, str) or not fname.strip() or "\x00" in fname or "\\" in fname:
        raise ValueError("Invalid update path.")
    parts = fname.split("/")
    if (
        fname.startswith("/")
        or any(part in ("", ".", "..") for part in parts)
        or any(any(char in '<>:"|?*' for char in part) or part.endswith((" ", ".")) for part in parts)
    ):
        raise ValueError(f"Unsafe update path: {fname}")
    root = os.path.realpath(BASE_DIR)
    target = os.path.abspath(os.path.join(root, *parts))
    resolved_target = os.path.realpath(target)
    if os.path.commonpath((root, resolved_target)) != root:
        raise ValueError(f"Unsafe update path: {fname}")
    return target

def _stage_update_file(url: str, destination: str) -> None:
    os.makedirs(os.path.dirname(destination), exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": "Jarvis-Updater"})
    with urllib.request.urlopen(request, timeout=15) as response, open(destination, "wb") as output:
        shutil.copyfileobj(response, output)
    if not os.path.isfile(destination) or os.path.getsize(destination) == 0:
        raise RuntimeError(f"Downloaded update file is empty: {os.path.basename(destination)}")


def _apply_staged_update(tmp_dir: str, files_to_update: list[str]) -> None:
    download_root = os.path.join(tmp_dir, "download")
    backup_root = os.path.join(tmp_dir, "backup")
    replaced = []
    try:
        for fname in files_to_update:
            target = _safe_update_target(fname)
            source = os.path.join(download_root, *fname.split("/"))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            backup = None
            if os.path.exists(target):
                backup = os.path.join(backup_root, *fname.split("/"))
                os.makedirs(os.path.dirname(backup), exist_ok=True)
                shutil.copy2(target, backup)
            os.replace(source, target)
            replaced.append((target, backup))
    except Exception:
        for target, backup in reversed(replaced):
            try:
                if backup and os.path.isfile(backup):
                    os.replace(backup, target)
                elif os.path.exists(target):
                    os.remove(target)
            except OSError:
                pass
        raise


def check_and_apply_update() -> str:
    if not os.path.exists(VER_FILE):
        return "Version file nahi mili."

    with open(VER_FILE, "r", encoding="utf-8") as f:
        local_cfg = json.load(f)

    local_ver = local_cfg.get("version", "1.0.0")
    repo = local_cfg.get("repo", "rustmofficialwork-lab/Jarvis")
    branch = local_cfg.get("branch", "main")
    raw_base = f"https://raw.githubusercontent.com/{repo}/{branch}"

    try:
        req = urllib.request.Request(f"{raw_base}/version.json", headers={"User-Agent": "Jarvis-Updater"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            remote_cfg = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return "Internet connected nahi hai ya update server reachable nahi hai."

    remote_ver = remote_cfg.get("version", local_ver)
    if _parse_ver(remote_ver) <= _parse_ver(local_ver):
        return f"Jarvis pehle se latest version {local_ver} par hai."

    if getattr(sys, "frozen", False):
        release_url = f"https://github.com/{repo}/releases/tag/jarvis-portable-v{remote_ver}"
        return (
            f"New standalone JARVIS version {remote_ver} is available. "
            f"Download the updated JARVIS.exe and replace your current file: {release_url}"
        )

    files_to_update = remote_cfg.get("files", ["brain.py", "main.py", "local_llm.py", "updater.py", "version.json"])
    if not isinstance(files_to_update, list) or not files_to_update or any(not isinstance(name, str) for name in files_to_update):
        return "Update manifest invalid."
    if len(set(files_to_update)) != len(files_to_update) or "version.json" not in files_to_update:
        return "Update manifest invalid."
    try:
        for fname in files_to_update:
            _safe_update_target(fname)
    except (TypeError, ValueError, OSError):
        return "Update manifest contains an unsafe file path."

    tmp_dir = tempfile.mkdtemp(prefix="jarvis_upd_", dir=BASE_DIR)
    update_applied = False

    try:
        download_root = os.path.join(tmp_dir, "download")
        for fname in files_to_update:
            dst = os.path.join(download_root, *fname.split("/"))
            _stage_update_file(f"{raw_base}/{fname}", dst)
            if fname.endswith((".py", ".pyw")):
                py_compile.compile(dst, doraise=True, cfile=dst + ".pyc")

        staged_version = os.path.join(download_root, "version.json")
        with open(staged_version, "r", encoding="utf-8") as handle:
            staged_cfg = json.load(handle)
        if _parse_ver(staged_cfg.get("version", "")) != _parse_ver(remote_ver):
            raise RuntimeError("Downloaded version manifest does not match the update.")

        _apply_staged_update(tmp_dir, files_to_update)
        update_applied = True

        pyw = os.path.join(BASE_DIR, ".venv", "Scripts", "pythonw.exe")
        if not os.path.isfile(pyw):
            pyw = os.path.join(BASE_DIR, "venv", "Scripts", "pythonw.exe")  # legacy install
        main_py = os.path.join(BASE_DIR, "main.py")
        if os.path.exists(pyw) and os.path.exists(main_py):
            subprocess.Popen([pyw, main_py], cwd=BASE_DIR)
            os._exit(0)

        return f"Jarvis version {remote_ver} par update ho gaya hai."
    except Exception as e:
        if update_applied:
            return f"Update files install ho gayi hain, lekin restart fail hua: {e}"
        return f"Update fail ho gaya, purana version safe hai: {e}"
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)