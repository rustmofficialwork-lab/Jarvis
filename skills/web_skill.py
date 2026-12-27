"""Safe web open, text extraction, and quick lookup helpers."""
from __future__ import annotations

import webbrowser
from typing import Dict

from core.desktop_automation import browser_extract_text

SKILL_DESCRIPTION = "Open URLs and extract text from webpages safely."
SKILL_ACTIONS = ["open_url", "fetch_page"]


def open_url(url: str) -> Dict[str, object]:
    clean = (url or "").strip()
    if not clean:
        return {"ok": False, "error": "Empty URL."}
    low = clean.lower()
    if "://" in low and not low.startswith(("http://", "https://")):
        return {"ok": False, "error": "Only http/https URLs allowed."}
    if low.startswith(("javascript:", "file:", "data:")):
        return {"ok": False, "error": "Blocked URL scheme."}
    if not low.startswith(("http://", "https://")):
        clean = "https://" + clean
    if not webbrowser.open(clean):
        return {"ok": False, "error": f"No browser accepted the URL: {clean}"}
    return {"ok": True, "output": f"Opened {clean}"}


def fetch_page(url: str) -> Dict[str, object]:
    res = browser_extract_text(url)
    if res.get("ok"):
        res["output"] = f"[{res.get('title')}] {str(res.get('text', ''))[:400]}"
    return res
