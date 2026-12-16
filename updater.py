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

    files_to_update = remote_cfg.get("files", ["brain.py", "main.py", "toggle_jarvis.pyw", "updater.py", "version.json"])
    tmp_dir = tempfile.mkdtemp(prefix="jarvis_upd_")

    try:
        for fname in files_to_update:
            url = f"{raw_base}/{fname}"
            dst = os.path.join(tmp_dir, fname)
            urllib.request.urlretrieve(url, dst)
            if fname.endswith(".py") or fname.endswith(".pyw"):
                py_compile.compile(dst, doraise=True)

        for fname in files_to_update:
            src = os.path.join(tmp_dir, fname)
            target = os.path.join(BASE_DIR, fname)
            if os.path.exists(target):
                shutil.copy2(target, target + ".old")
            shutil.copy2(src, target)

        pyw = os.path.join(BASE_DIR, ".venv", "Scripts", "pythonw.exe")
        if not os.path.isfile(pyw):
            pyw = os.path.join(BASE_DIR, "venv", "Scripts", "pythonw.exe")  # legacy install
        main_py = os.path.join(BASE_DIR, "main.py")
        if os.path.exists(pyw) and os.path.exists(main_py):
            subprocess.Popen([pyw, main_py], cwd=BASE_DIR)
            os._exit(0)

        return f"Jarvis version {remote_ver} par update ho gaya hai."
    except Exception as e:
        return f"Update fail ho gaya, purana version safe hai: {e}"
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)