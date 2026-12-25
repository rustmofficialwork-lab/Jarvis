"""Real-time Screen Vision: capture screen and inspect via multimodal LLM."""
from __future__ import annotations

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
    except Exception as exc:
        if output_path is None:
            dest.unlink(missing_ok=True)
        return {"ok": False, "error": f"Screenshot unavailable (install mss or Pillow): {exc}"}


def analyze_screen(llm: LLMRouter, prompt: str, keep_file: bool = False) -> Dict[str, object]:
    cap = capture_screenshot()
    if not cap.get("ok"):
        return cap
    img_path = Path(str(cap["path"]))
    try:
        resp = llm.analyze_image(img_path, prompt or "Describe what is on this screen and highlight any errors.")
        return {
            "ok": bool(resp.text),
            "analysis": resp.text,
            "provider": resp.provider,
            "model": resp.model,
            "error": resp.error,
        }
    finally:
        if not keep_file:
            img_path.unlink(missing_ok=True)
