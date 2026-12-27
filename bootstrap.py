"""Zero-touch first-run bootstrap & smart dependency fixer for JARVIS v5.1."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from config import BASE_DIR, ensure_directories, load_dotenv_file

FALLBACK_PACKAGES: Dict[str, str] = {
    "pyaudio": "sounddevice",
}


def check_python_version() -> bool:
    return sys.version_info >= (3, 10)


def ensure_default_files(base_dir: Path = BASE_DIR) -> List[str]:
    """Create missing config/data files cleanly without overwriting user edits."""
    ensure_directories(base_dir)
    created: List[str] = []

    env_path = base_dir / ".env"
    env_example = base_dir / ".env.example"
    if not env_path.exists():
        if env_example.exists():
            shutil.copy2(env_example, env_path)
        else:
            env_path.write_text("PROVIDER_ORDER=cerebras,groq,gemini,openrouter,nvidia,ollama,offline\n", encoding="utf-8")
        created.append(".env")

    version_path = base_dir / "version.json"
    if not version_path.exists():
        version_path.write_text(
            json.dumps(
                {
                    "name": "JARVIS",
                    "version": "5.5.0",
                    "channel": "stable",
                    "min_python": "3.10",
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        created.append("version.json")

    mcp_path = base_dir / "data" / "mcp_servers.json"
    mcp_example = base_dir / "data" / "mcp_servers.example.json"
    if not mcp_path.exists():
        if mcp_example.exists():
            shutil.copy2(mcp_example, mcp_path)
        else:
            mcp_path.write_text(json.dumps({"servers": {}}, indent=2), encoding="utf-8")
        created.append("data/mcp_servers.json")

    defaults = {
        "data/error_log.json": [],
        "data/learned_reflexes.json": [],
        "data/usage_stats.json": {"total_calls": 0, "providers": {}, "estimated_cost_usd": 0.0},
        "data/heal_history.json": [],
    }
    for rel, payload in defaults.items():
        target = base_dir / rel
        if not target.exists():
            target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            created.append(rel)
        else:
            # Auto-repair corrupted or wrong-type JSON files
            try:
                parsed = json.loads(target.read_text(encoding="utf-8"))
                if not isinstance(parsed, type(payload)):
                    raise ValueError("unexpected JSON root type")
            except (json.JSONDecodeError, OSError, ValueError):
                backup = target.with_suffix(".corrupt.bak")
                try:
                    shutil.copy2(target, backup)
                except OSError:
                    pass
                target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
                created.append(f"{rel} (repaired)")
    return created


def parse_requirements(req_path: Path) -> List[str]:
    if not req_path.exists():
        return []
    pkgs: List[str] = []
    for raw in req_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.split("#", 1)[0].strip()
        if line:
            pkgs.append(line)
    return pkgs


def _pip_install(package: str, timeout: int = 120) -> Tuple[bool, str]:
    try:
        res = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "-q", package],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return res.returncode == 0, (res.stderr or res.stdout).strip()
    except (subprocess.SubprocessError, OSError) as exc:
        return False, str(exc)


def install_requirements(req_path: Path, optional: bool = False) -> Dict[str, List[str]]:
    """Install requirements with retry + smart fallback swaps."""
    report: Dict[str, List[str]] = {"installed": [], "fallback": [], "failed": []}
    packages = parse_requirements(req_path)
    if not packages:
        return report

    subprocess.run(
        [sys.executable, "-m", "pip", "install", "--upgrade", "pip", "-q"],
        capture_output=True,
        timeout=90,
        check=False,
    )

    for pkg in packages:
        ok, err = _pip_install(pkg)
        if ok:
            report["installed"].append(pkg)
            continue
        pkg_name = pkg.split("==")[0].split(">=")[0].split("<=")[0].strip().lower()
        fallback = FALLBACK_PACKAGES.get(pkg_name)
        if fallback:
            fb_ok, _ = _pip_install(fallback)
            if fb_ok:
                report["fallback"].append(f"{pkg} -> {fallback}")
                continue
        if optional:
            report["failed"].append(f"{pkg} (optional skipped: {err[:120]})")
        else:
            ok2, err2 = _pip_install(pkg)
            if ok2:
                report["installed"].append(pkg)
            else:
                report["failed"].append(f"{pkg}: {err2[:120]}")
    return report


def run_bootstrap(
    install_optional: bool = False,
    progress_callback: Optional[Callable[[str, int], None]] = None,
) -> Dict[str, object]:
    """Run first-launch auto-setup with live JARVIS-style status messages."""
    messages: List[str] = []

    def _emit(msg: str, pct: int) -> None:
        messages.append(msg)
        print(f"[{pct:3d}%] {msg}")
        if progress_callback is not None:
            try:
                progress_callback(msg, pct)
            except Exception:
                pass

    if not check_python_version():
        err_msg = f"Python 3.10+ required, found {sys.version.split()[0]}."
        _emit(err_msg, 0)
        return {"ok": False, "error": "python_version", "messages": messages, "auto_setup_ready": False}

    _emit("System initialize ho raha hai — zaroori files check kar raha hoon...", 10)
    created = ensure_default_files(BASE_DIR)
    load_dotenv_file(BASE_DIR / ".env")

    auto_opt = install_optional or os.environ.get("JARVIS_AUTO_INSTALL_OPTIONAL", "").strip().lower() in {
        "1", "true", "yes", "on"
    }

    _emit("Required packages setup ho rahe hain, thoda wait kijiye...", 30)
    core_report = install_requirements(BASE_DIR / "requirements.txt", optional=False)

    opt_report = {"installed": [], "fallback": [], "failed": []}
    if auto_opt:
        _emit("Optional voice aur automation modules install ho rahe hain...", 65)
        opt_report = install_requirements(BASE_DIR / "requirements-optional.txt", optional=True)

    _emit("Final checks aur configuration verify kar raha hoon...", 90)
    if created:
        print(f"            Files created/repaired: {', '.join(created)}")
    if core_report["failed"]:
        print(f"[WARN] Some core installs failed: {core_report['failed']}")
    if auto_opt and opt_report["failed"]:
        print(f"[INFO] Skipped optional extras: {len(opt_report['failed'])} (offline fallbacks active)")

    if core_report["failed"]:
        _emit("System ready hai, par kuch core packages miss hue — please internet/logs check karein.", 100)
    else:
        _emit("All systems online. Main ready hoon, Boss!", 100)

    return {
        "ok": True,
        "auto_setup_ready": not bool(core_report["failed"]),
        "messages": messages,
        "created": created,
        "core_install": core_report,
        "optional_install": opt_report,
    }


if __name__ == "__main__":
    want_opt = "--full" in sys.argv or "--optional" in sys.argv
    result = run_bootstrap(install_optional=want_opt)
    sys.exit(0 if result.get("ok") else 1)
