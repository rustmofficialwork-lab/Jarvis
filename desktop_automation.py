"""Hybrid OS & Browser control: native APIs first, optional GUI/Playwright fallback."""
from __future__ import annotations

import html as html_mod
import os
import re
import shutil
import subprocess
import urllib.request
import webbrowser
from typing import Dict, List

from core.safety import classify_command

SAFE_APP_ALIASES: Dict[str, List[str]] = {
    "chrome": ["chrome", "google-chrome", "chromium"],
    "edge": ["msedge"],
    "firefox": ["firefox"],
    "vscode": ["code"],
    "vs code": ["code"],
    "notepad": ["notepad"],
    "calculator": ["calc", "gnome-calculator"],
    "calc": ["calc"],
    "explorer": ["explorer", "nautilus"],
    "terminal": ["wt", "cmd", "gnome-terminal", "x-terminal-emulator"],
    "paint": ["mspaint"],
}

_WINDOWS_CONSOLE_APPS = {"cmd", "powershell", "pwsh"}


def open_application(app_name: str) -> Dict[str, object]:
    key = (app_name or "").strip().lower()
    if not key:
        return {"ok": False, "error": "Empty app name"}
    if key.startswith(("http://", "https://", "www.")):
        url = key if key.startswith("http") else f"https://{key}"
        webbrowser.open(url)
        return {"ok": True, "output": f"Opened URL: {url}"}

    candidates = SAFE_APP_ALIASES.get(key, [key])
    for cand in candidates:
        parts = cand.split()
        exe = shutil.which(parts[0])
        if exe or (os.name == "nt" and parts[0] in {"calc", "notepad", "mspaint", "explorer", "cmd", "wt", "msedge"}):
            try:
                if os.name == "nt":
                    # Do NOT pass CREATE_NO_WINDOW (0x08000000), otherwise cmd/terminal launches hidden.
                    flags = 0x00000010 if parts[0].lower() in _WINDOWS_CONSOLE_APPS else 0
                    subprocess.Popen(parts, shell=False, creationflags=flags)
                else:
                    subprocess.Popen(parts, shell=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return {"ok": True, "output": f"Launched {app_name}"}
            except Exception as exc:
                return {"ok": False, "error": f"Failed to launch {app_name}: {exc}"}
    return {"ok": False, "error": f"Application '{app_name}' not found on PATH."}


def run_safe_cli(args: List[str], timeout: int = 20) -> Dict[str, object]:
    joined = " ".join(args)
    verdict = classify_command(joined)
    if not verdict.allowed:
        return {"ok": False, "blocked": True, "error": "; ".join(verdict.reasons)}
    if verdict.risk == "confirm":
        return {"ok": False, "needs_confirmation": True, "error": "; ".join(verdict.reasons)}
    try:
        res = subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)
        return {
            "ok": res.returncode == 0,
            "returncode": res.returncode,
            "stdout": res.stdout.strip()[:4000],
            "stderr": res.stderr.strip()[:2000],
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def gui_click(x: int, y: int) -> Dict[str, object]:
    try:
        import pyautogui  # type: ignore
        pyautogui.click(x, y)
        return {"ok": True, "output": f"Clicked ({x}, {y})"}
    except Exception as exc:
        return {"ok": False, "error": f"GUI automation unavailable (install pyautogui): {exc}"}


def gui_type(text: str) -> Dict[str, object]:
    try:
        import pyautogui  # type: ignore
        pyautogui.write(text, interval=0.02)
        return {"ok": True, "output": f"Typed {len(text)} chars"}
    except Exception as exc:
        return {"ok": False, "error": f"GUI typing unavailable (install pyautogui): {exc}"}


def browser_extract_text(url: str, timeout_ms: int = 15000) -> Dict[str, object]:
    if not url.startswith(("http://", "https://")):
        return {"ok": False, "error": "Only http/https URLs allowed."}
    try:
        from playwright.sync_api import sync_playwright  # type: ignore
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(url, timeout=timeout_ms)
            text = page.inner_text("body")
            title = page.title()
            browser.close()
        return {"ok": True, "title": title, "text": text[:5000], "engine": "playwright"}
    except Exception:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "JARVIS-v4/1.0"})
            with urllib.request.urlopen(req, timeout=12) as resp:
                raw_html = resp.read().decode("utf-8", errors="ignore")
            m = re.search(r"<title[^>]*>(.*?)</title>", raw_html, flags=re.IGNORECASE | re.DOTALL)
            title = html_mod.unescape(m.group(1).strip()) if m else url
            stripped = re.sub(r"<(script|style).*?>.*?</\1>", " ", raw_html, flags=re.IGNORECASE | re.DOTALL)
            stripped = re.sub(r"<[^>]+>", " ", stripped)
            clean = html_mod.unescape(re.sub(r"\s+", " ", stripped).strip())
            return {"ok": True, "title": title, "text": clean[:5000], "engine": "urllib"}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
