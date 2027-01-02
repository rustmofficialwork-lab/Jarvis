"""Persistent Live Browser Co-Pilot for JARVIS (Playwright persistent Chromium + safety gates).

Preserves user login sessions inside `data/browser_profile`, supports multi-turn
navigate -> read -> click -> fill -> scroll workflows, and enforces strict URL
and payment/order confirmation safety gates.
"""
from __future__ import annotations

import ipaddress
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse


_SENSITIVE_WEB_RE = re.compile(
    r"\b(?:pay|payment|checkout|place\s+order|buy\s+now|confirm\s+order|purchase|"
    r"transfer|send\s+money|delete\s+account|remove\s+account|unsubscribe|submit\s+payment)\b",
    re.IGNORECASE,
)


def validate_browser_url(url: str) -> tuple[bool, str]:
    """Ensure only safe public http(s) URLs are opened by the browser co-pilot."""
    raw = (url or "").strip()
    if not raw:
        return False, "URL khali hai."
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", raw):
        raw = "https://" + raw
    parsed = urlparse(raw)
    if parsed.scheme not in {"http", "https"}:
        return False, f"Unsupported URL scheme: {parsed.scheme}"
    host = (parsed.hostname or "").strip().lower()
    if not host or host in {"localhost", "127.0.0.1", "0.0.0.0", "::1"}:
        return False, "Localhost/loopback URLs browser co-pilot se blocked hain."
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            return False, "Private/internal IP addresses browser co-pilot se blocked hain."
    except ValueError:
        pass
    return True, raw


def is_sensitive_browser_target(target: str) -> bool:
    return bool(_SENSITIVE_WEB_RE.search(target or ""))


class BrowserCoPilot:
    """Thread-safe persistent Playwright Chromium session manager for JARVIS."""

    def __init__(self, profile_dir: Path, headless: bool = False):
        self.profile_dir = Path(profile_dir)
        self.headless = bool(headless)
        self._lock = threading.RLock()
        self._pw: Any = None
        self._context: Any = None
        self._page: Any = None

    def _ensure_page(self) -> tuple[bool, str]:
        if self._page is not None:
            try:
                if not self._page.is_closed():
                    return True, ""
            except Exception:
                self._page = None
        try:
            from playwright.sync_api import sync_playwright  # type: ignore
        except ImportError:
            return False, "Playwright install nahi hai (`pip install playwright` + `playwright install chromium`)."
        try:
            self.profile_dir.mkdir(parents=True, exist_ok=True)
            if self._pw is None:
                self._pw = sync_playwright().start()
            if self._context is None:
                self._context = self._pw.chromium.launch_persistent_context(
                    user_data_dir=str(self.profile_dir),
                    headless=self.headless,
                    viewport={"width": 1280, "height": 800},
                )
            pages = self._context.pages
            self._page = pages[0] if pages else self._context.new_page()
            return True, ""
        except Exception as exc:
            self.close()
            return False, f"Browser launch fail hua: {exc}"

    def navigate(self, url: str, timeout_ms: int = 18000) -> Dict[str, object]:
        ok_url, safe_url = validate_browser_url(url)
        if not ok_url:
            return {"ok": False, "error": safe_url}
        with self._lock:
            ready, err = self._ensure_page()
            if not ready:
                return {"ok": False, "error": err}
            try:
                self._page.goto(safe_url, wait_until="domcontentloaded", timeout=timeout_ms)
                title = str(self._page.title() or "").strip()
                final_url = str(self._page.url or safe_url)
                snippet = self._extract_visible_text(max_chars=700)
                return {
                    "ok": True,
                    "title": title,
                    "url": final_url,
                    "snippet": snippet,
                    "output": f"Opened '{title or final_url}'. {snippet[:260]}".strip(),
                }
            except Exception as exc:
                return {"ok": False, "error": f"Page open nahi ho paya: {exc}"}

    def _extract_visible_text(self, max_chars: int = 2500) -> str:
        if self._page is None:
            return ""
        try:
            raw = str(self._page.inner_text("body") or "")
            return re.sub(r"\s+", " ", raw).strip()[:max_chars]
        except Exception:
            return ""

    def read_page(self, max_chars: int = 2800) -> Dict[str, object]:
        with self._lock:
            if self._page is None:
                return {"ok": False, "error": "Abhi koi browser page khula nahi hai, Boss."}
            try:
                title = str(self._page.title() or "").strip()
                url = str(self._page.url or "")
                text = self._extract_visible_text(max_chars=max_chars)
                return {
                    "ok": True,
                    "title": title,
                    "url": url,
                    "text": text,
                    "output": f"Page: {title} ({url})\n{text[:1000]}",
                }
            except Exception as exc:
                return {"ok": False, "error": f"Page read fail hua: {exc}"}

    def click(self, target: str, *, confirmed: bool = False) -> Dict[str, object]:
        clean = (target or "").strip()
        if not clean:
            return {"ok": False, "error": "Click karne ke liye button ya link ka naam bataiye."}
        if not confirmed and is_sensitive_browser_target(clean):
            return {
                "ok": True,
                "needs_confirmation": True,
                "pending_step": {
                    "action": "skill",
                    "params": {"skill": "browser_skill", "action": "click", "args": {"target": clean, "confirmed": True}},
                    "reason": f"Browser me '{clean}' par click karna",
                },
                "output": f"Boss, '{clean}' ek sensitive web button lag raha hai. Kya main is par click karun? 'Haan' ya 'Cancel' boliye.",
            }
        with self._lock:
            if self._page is None:
                return {"ok": False, "error": "Pehle koi website open kijiye, Boss."}
            try:
                for locator in (
                    self._page.get_by_role("button", name=re.compile(re.escape(clean), re.I)).first,
                    self._page.get_by_role("link", name=re.compile(re.escape(clean), re.I)).first,
                    self._page.get_by_text(clean, exact=False).first,
                ):
                    try:
                        if locator.count() > 0:
                            locator.click(timeout=4000)
                            return {"ok": True, "clicked": clean, "output": f"Browser me '{clean}' par click kar diya."}
                    except Exception:
                        continue
                self._page.locator(clean).first.click(timeout=3500)
                return {"ok": True, "clicked": clean, "output": f"Browser me '{clean}' par click kar diya."}
            except Exception as exc:
                return {"ok": False, "error": f"'{clean}' element browser me click nahi ho paya: {exc}"}

    def fill(self, target: str, text: str, *, submit: bool = False, confirmed: bool = False) -> Dict[str, object]:
        clean = (target or "").strip()
        if not clean:
            return {"ok": False, "error": "Kis input field me type karna hai woh bataiye."}
        if submit and not confirmed and is_sensitive_browser_target(f"{clean} {text}"):
            return {
                "ok": True,
                "needs_confirmation": True,
                "pending_step": {
                    "action": "skill",
                    "params": {
                        "skill": "browser_skill",
                        "action": "fill",
                        "args": {"target": clean, "text": text, "submit": True, "confirmed": True},
                    },
                    "reason": f"Browser form '{clean}' submit karna",
                },
                "output": f"Boss, '{clean}' form submit karna sensitive ho sakta hai. 'Haan' ya 'Cancel' boliye.",
            }
        with self._lock:
            if self._page is None:
                return {"ok": False, "error": "Pehle koi website open kijiye, Boss."}
            try:
                loc = None
                for cand in (
                    self._page.get_by_placeholder(re.compile(re.escape(clean), re.I)).first,
                    self._page.get_by_label(re.compile(re.escape(clean), re.I)).first,
                    self._page.get_by_role("textbox", name=re.compile(re.escape(clean), re.I)).first,
                ):
                    try:
                        if cand.count() > 0:
                            loc = cand
                            break
                    except Exception:
                        continue
                if loc is None:
                    loc = self._page.locator(clean).first
                loc.fill(text, timeout=4000)
                if submit:
                    loc.press("Enter")
                return {
                    "ok": True,
                    "output": f"'{clean}' me type kar diya" + (" aur submit kar diya." if submit else "."),
                }
            except Exception as exc:
                return {"ok": False, "error": f"'{clean}' field me type nahi ho paya: {exc}"}

    def scroll(self, direction: str = "down", amount: int = 600) -> Dict[str, object]:
        dy = abs(int(amount)) * (-1 if (direction or "").strip().lower() in {"up", "upar"} else 1)
        with self._lock:
            if self._page is None:
                return {"ok": False, "error": "Abhi koi browser page khula nahi hai."}
            try:
                self._page.mouse.wheel(0, dy)
                return {"ok": True, "output": f"Page {'upar' if dy < 0 else 'neeche'} scroll kar diya."}
            except Exception as exc:
                return {"ok": False, "error": f"Scroll fail hua: {exc}"}

    def close(self) -> None:
        with self._lock:
            for obj_name in ("_context", "_pw"):
                obj = getattr(self, obj_name, None)
                setattr(self, obj_name, None)
                if obj is not None:
                    try:
                        if obj_name == "_context":
                            obj.close()
                        else:
                            obj.stop()
                    except Exception:
                        pass
            self._page = None
