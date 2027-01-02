"""Real-time Screen Vision: capture screen and inspect via multimodal LLM."""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, Optional

from core.llm_clients import LLMRouter


def capture_screenshot(output_path: Optional[Path] = None) -> Dict[str, object]:
    if output_path is not None:
        dest = Path(output_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
    else:
        with tempfile.NamedTemporaryFile(prefix="jarvis_screen_", suffix=".png", delete=False) as tf:
            dest = Path(tf.name)
    try:
        import mss  # type: ignore
        with mss.mss() as sct:
            sct.shot(output=str(dest))
        return {"ok": True, "path": str(dest), "engine": "mss"}
    except Exception:
        pass
    try:
        from PIL import ImageGrab  # type: ignore
        img = ImageGrab.grab()
        img.save(str(dest), "PNG")
        return {"ok": True, "path": str(dest), "engine": "pillow"}
    except Exception:
        pass
    # Native CLI fallbacks for macOS & Linux
    cli_cmds = []
    if sys.platform == "darwin" and shutil.which("screencapture"):
        cli_cmds.append(("screencapture", ["screencapture", "-x", str(dest)]))
    elif sys.platform.startswith("linux"):
        if shutil.which("grim"):
            cli_cmds.append(("grim", ["grim", str(dest)]))
        if shutil.which("gnome-screenshot"):
            cli_cmds.append(("gnome-screenshot", ["gnome-screenshot", "-f", str(dest)]))
        if shutil.which("scrot"):
            cli_cmds.append(("scrot", ["scrot", str(dest)]))
    for name, cmd in cli_cmds:
        try:
            res = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=10, check=False)
            if res.returncode == 0 and dest.exists() and dest.stat().st_size > 0:
                return {"ok": True, "path": str(dest), "engine": name}
        except Exception:
            continue
    if output_path is None:
        dest.unlink(missing_ok=True)
    return {"ok": False, "error": "Screenshot unavailable (install mss/Pillow or OS screenshot utility)."}


def analyze_screen(llm: LLMRouter, prompt: str, keep_file: bool = False) -> Dict[str, object]:
    cap = capture_screenshot()
    if not cap.get("ok"):
        return cap
    img_path = Path(str(cap["path"]))
    try:
        resp = llm.analyze_image(img_path, prompt or "Describe what is on this screen and highlight any errors.")
        analysis = (resp.text or "").strip()
        succeeded = bool(analysis) and resp.provider != "offline"
        if not succeeded:
            # Graceful live fallback: inspect active Windows UI tree (works even without a Gemini/OpenAI vision key)
            try:
                from core.ui_automation import format_ui_summary, inspect_active_window_ui
                ui = inspect_active_window_ui(max_elements=20)
                if ui.get("ok"):
                    summary = format_ui_summary(ui)
                    if summary:
                        return {
                            "ok": True,
                            "analysis": f"Screen captured. {summary}",
                            "provider": "windows-uia",
                            "model": "uia-tree",
                            "error": "",
                        }
            except Exception:
                pass
        return {
            "ok": succeeded,
            "analysis": analysis if succeeded else "",
            "provider": resp.provider,
            "model": resp.model,
            "error": resp.error or (
                "" if succeeded else "Screen was captured, but no configured vision provider returned an analysis."
            ),
        }
    finally:
        if not keep_file:
            img_path.unlink(missing_ok=True)
