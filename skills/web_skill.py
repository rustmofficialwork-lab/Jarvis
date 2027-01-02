"""Safe web open, text extraction, and live web search helpers."""
from __future__ import annotations

import html as html_mod
import re
import urllib.parse
import webbrowser
from typing import Dict, List

from core.desktop_automation import browser_extract_text

SKILL_DESCRIPTION = "Open URLs, play YouTube videos, extract webpage text, check live weather, and run live web searches safely."
SKILL_ACTIONS = ["open_url", "play_youtube", "fetch_page", "search_web", "get_weather"]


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
    """Perform a live web search via DuckDuckGo HTML with automatic Instant Answer JSON fallback."""
    clean = (query or "").strip()
    if not clean:
        return {"ok": False, "error": "Empty search query."}
    lim = max(1, min(int(max_results), 8))
    url = f"https://html.duckduckgo.com/html/?q={urllib.parse.quote_plus(clean)}"
    items: List[Dict[str, str]] = []
    last_err = ""
    try:
        from core.http_client import request_text
        raw_html = request_text(url, timeout=10.0)
        items = _parse_ddg_html(raw_html, max_results=lim)
    except Exception as exc:
        last_err = str(exc)

    if not items:
        try:
            from core.http_client import request_json
            api_url = f"https://api.duckduckgo.com/?q={urllib.parse.quote_plus(clean)}&format=json&no_html=1&skip_disambig=1"
            data = request_json(api_url, timeout=8.0)
            abstract = str(data.get("AbstractText") or "").strip()
            heading = str(data.get("Heading") or clean).strip()
            abstract_url = str(data.get("AbstractURL") or "").strip()
            if abstract:
                items.append({"title": heading[:160], "url": abstract_url[:300], "snippet": abstract[:320]})
            for rel in (data.get("RelatedTopics") or []):
                if len(items) >= lim:
                    break
                if isinstance(rel, dict) and rel.get("Text"):
                    txt = str(rel.get("Text")).strip()
                    first_url = str(rel.get("FirstURL") or "").strip()
                    items.append({"title": txt[:100], "url": first_url[:300], "snippet": txt[:260]})
        except Exception as exc2:
            if not last_err:
                last_err = str(exc2)

    if not items:
        if last_err:
            return {"ok": False, "query": clean, "error": f"Web search failed: {last_err}"}
        return {"ok": True, "query": clean, "results": [], "output": f"No live results parsed for '{clean}'."}
    lines = [
        f"{i}. {item['title']} — {item['snippet']}" + (f" ({item['url']})" if item.get("url") else "")
        for i, item in enumerate(items, start=1)
    ]
    return {
        "ok": True,
        "query": clean,
        "results": items,
        "output": "\n".join(lines)[:2000],
    }


def get_weather(city: str = "", context: Dict[str, object] | None = None) -> Dict[str, object]:
    """Fetch live weather without an API key (uses remembered user city when omitted)."""
    target = (city or "").strip(" ?!.,।")
    if not target and context:
        mem = context.get("memory")
        if mem is not None and hasattr(mem, "get_preference"):
            try:
                saved_city = mem.get_preference("city")
                if saved_city:
                    target = str(saved_city).strip()
            except Exception:
                pass
    query_part = urllib.parse.quote(target) if target else ""
    url = f"https://wttr.in/{query_part}?format=j1"
    try:
        from core.http_client import request_json
        data = request_json(url, timeout=8.0)
        current = (data.get("current_condition") or [{}])[0]
        area = (data.get("nearest_area") or [{}])[0]
        area_name = target or str(((area.get("areaName") or [{}])[0]).get("value") or "aapki location").strip()
        temp_c = current.get("temp_C", "?")
        feels_c = current.get("FeelsLikeC", temp_c)
        humidity = current.get("humidity", "?")
        wind = current.get("windspeedKmph", "?")
        desc = str(((current.get("weatherDesc") or [{}])[0]).get("value") or "Clear").strip()
        summary = (
            f"{area_name} me abhi {temp_c}°C hai (feels like {feels_c}°C), "
            f"mausam {desc}, humidity {humidity}% aur wind {wind} km/h hai."
        )
        return {
            "ok": True,
            "city": area_name,
            "temp_c": temp_c,
            "condition": desc,
            "output": summary,
        }
    except Exception as exc:
        fallback = search_web(f"weather {target or 'today'}", max_results=2)
        if fallback.get("ok") and fallback.get("results"):
            top = fallback["results"][0]
            return {
                "ok": True,
                "city": target or "current location",
                "output": f"Live weather check ({target or 'today'}): {top.get('snippet') or top.get('title')}",
            }
        return {"ok": False, "error": f"Live weather fetch nahi ho paaya: {exc}"}


def play_youtube(query: str) -> Dict[str, object]:
    """Play the top matching YouTube video for a voice query directly in the browser."""
    clean = (query or "").strip(" ?!.,।")
    if not clean:
        return open_url("https://www.youtube.com")
    search_url = f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(clean)}"
    target_url = search_url
    try:
        from core.http_client import request_text
        raw = request_text(search_url, timeout=6.0)
        m = re.search(r'"videoId"\s*:\s*"([A-Za-z0-9_-]{11})"', raw)
        if m:
            target_url = f"https://www.youtube.com/watch?v={m.group(1)}"
    except Exception:
        pass
    if not webbrowser.open(target_url):
        return {"ok": False, "error": f"Browser could not open YouTube URL: {target_url}"}
    return {
        "ok": True,
        "url": target_url,
        "query": clean,
        "output": f"YouTube par '{clean}' chala diya Boss.",
    }
