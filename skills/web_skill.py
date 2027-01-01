"""Safe web open, text extraction, and live web search helpers."""
from __future__ import annotations

import html as html_mod
import re
import urllib.parse
import webbrowser
from typing import Dict, List

from core.desktop_automation import browser_extract_text

SKILL_DESCRIPTION = "Open URLs, extract webpage text, and run live web searches safely."
SKILL_ACTIONS = ["open_url", "fetch_page", "search_web"]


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


def _parse_ddg_html(raw_html: str, max_results: int = 5) -> List[Dict[str, str]]:
    """Parse DuckDuckGo lightweight HTML search results into structured items."""
    results: List[Dict[str, str]] = []
    links = re.findall(
        r'<a[^>]+class="[^"]*result__a[^"]*"[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
        raw_html,
        flags=re.IGNORECASE | re.DOTALL,
    )
    snippets = re.findall(
        r'class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</(?:a|div|span)>',
        raw_html,
        flags=re.IGNORECASE | re.DOTALL,
    )
    for idx, (raw_href, raw_title) in enumerate(links[: max(1, min(int(max_results), 8))]):
        href = html_mod.unescape(raw_href).strip()
        parsed = urllib.parse.urlparse(href)
        qs = urllib.parse.parse_qs(parsed.query)
        if "uddg" in qs and qs["uddg"]:
            href = qs["uddg"][0]
        title = html_mod.unescape(re.sub(r"<[^>]+>", "", raw_title)).strip()
        snippet = ""
        if idx < len(snippets):
            snippet = html_mod.unescape(re.sub(r"<[^>]+>", "", snippets[idx])).strip()
        if title and href.startswith(("http://", "https://")):
            results.append({"title": title[:160], "url": href[:300], "snippet": snippet[:260]})
    return results


def search_web(query: str, max_results: int = 5) -> Dict[str, object]:
    """Perform a live web search via DuckDuckGo HTML endpoint (no API key required)."""
    clean = (query or "").strip()
    if not clean:
        return {"ok": False, "error": "Empty search query."}
    lim = max(1, min(int(max_results), 8))
    url = f"https://html.duckduckgo.com/html/?q={urllib.parse.quote_plus(clean)}"
    try:
        from core.http_client import request_text
        raw_html = request_text(url, timeout=10.0)
        items = _parse_ddg_html(raw_html, max_results=lim)
        if not items:
            return {"ok": True, "query": clean, "results": [], "output": f"No live results parsed for '{clean}'."}
        lines = [
            f"{i}. {item['title']} — {item['snippet']} ({item['url']})"
            for i, item in enumerate(items, start=1)
        ]
        return {
            "ok": True,
            "query": clean,
            "results": items,
            "output": "\n".join(lines)[:2000],
        }
    except Exception as exc:
        return {"ok": False, "query": clean, "error": f"Web search failed: {exc}"}
