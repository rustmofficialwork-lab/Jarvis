"""Live Browser Co-Pilot Skill: web navigation, form filling, clicking, scrolling, reading & price comparison."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.browser_agent import BrowserCoPilot

SKILL_DESCRIPTION = (
    "Live browser co-pilot: navigate websites, click web buttons/links, fill forms, "
    "scroll/read live pages, and compare product prices across stores."
)
SKILL_ACTIONS = [
    "navigate",
    "click",
    "fill",
    "scroll",
    "read_page",
    "compare_prices",
    "close_browser",
]


def _get_copilot(context: Optional[Dict[str, Any]]) -> BrowserCoPilot:
    ctx = context or {}
    existing = ctx.get("browser_agent")
    if isinstance(existing, BrowserCoPilot):
        return existing
    cfg = ctx.get("config")
    prof = (Path(cfg.data_dir) / "browser_profile") if (cfg and hasattr(cfg, "data_dir")) else (Path.cwd() / "data" / "browser_profile")
    return BrowserCoPilot(prof, headless=True)


def navigate(url: str = "", context: Optional[Dict[str, Any]] = None) -> Dict[str, object]:
    return _get_copilot(context).navigate(url)


def click(target: str = "", confirmed: bool = False, context: Optional[Dict[str, Any]] = None) -> Dict[str, object]:
    return _get_copilot(context).click(target, confirmed=confirmed)


def fill(
    target: str = "",
    text: str = "",
    submit: bool = False,
    confirmed: bool = False,
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, object]:
    return _get_copilot(context).fill(target, text, submit=submit, confirmed=confirmed)


def scroll(direction: str = "down", amount: int = 600, context: Optional[Dict[str, Any]] = None) -> Dict[str, object]:
    return _get_copilot(context).scroll(direction=direction, amount=amount)


def read_page(max_chars: int = 2800, context: Optional[Dict[str, Any]] = None) -> Dict[str, object]:
    return _get_copilot(context).read_page(max_chars=max_chars)


def close_browser(context: Optional[Dict[str, Any]] = None) -> Dict[str, object]:
    ctx = context or {}
    existing = ctx.get("browser_agent")
    if isinstance(existing, BrowserCoPilot):
        existing.close()
    return {"ok": True, "output": "Browser co-pilot session band kar diya, Boss."}


def compare_prices(product: str = "", context: Optional[Dict[str, Any]] = None) -> Dict[str, object]:
    """Compare live online prices for a product across Amazon India, Flipkart, and web listings."""
    clean = (product or "").strip()
    if not clean:
        return {"ok": False, "error": "Kis product ka price compare karna hai, Boss?"}
    ctx = context or {}
    llm = ctx.get("llm")

    findings: List[str] = []
    try:
        from skills.web_skill import search_web
        for label, q in (
            ("Amazon India", f"{clean} price Amazon India"),
            ("Flipkart", f"{clean} price Flipkart"),
        ):
            res = search_web(q, max_results=3)
            if res.get("ok") and isinstance(res.get("results"), list):
                for item in res["results"][:2]:
                    if isinstance(item, dict):
                        title = str(item.get("title") or "").strip()
                        snip = re.sub(r"https?://\S+", "", str(item.get("snippet") or "")).strip()
                        if title or snip:
                            findings.append(f"[{label}] {title}: {snip}")
    except Exception:
        pass

    if not findings:
        return {
            "ok": False,
            "error": f"'{clean}' ke live prices abhi fetch nahi ho paaye — internet check kijiye.",
        }

    evidence = "\n".join(findings[:6])
    if llm is not None and hasattr(llm, "generate"):
        try:
            resp = llm.generate(
                f"Compare prices for '{clean}' in India based strictly on these live snippets:\n{evidence}\n\n"
                "Give a crisp 2-3 sentence Hinglish/English comparison with best deal & approximate INR prices (no raw URLs).",
                system="You are JARVIS Shopping Analyst. Be concise, accurate, and clear.",
                tier="fast",
                task_type="research",
            )
            if getattr(resp, "provider", "offline") != "offline" and len(str(resp.text or "").strip()) >= 15:
                return {"ok": True, "product": clean, "output": str(resp.text).strip()}
        except Exception:
            pass

    return {
        "ok": True,
        "product": clean,
        "output": f"{clean} price comparison: " + " | ".join(findings[:3]),
    }


def execute(action: str, params: Dict[str, Any], context: Optional[Dict[str, Any]] = None) -> Dict[str, object]:
    act = (action or "").strip().lower()
    prm = params or {}
    if act == "navigate":
        return navigate(url=str(prm.get("url") or ""), context=context)
    if act == "click":
        return click(target=str(prm.get("target") or ""), confirmed=bool(prm.get("confirmed", False)), context=context)
    if act == "fill":
        return fill(
            target=str(prm.get("target") or ""),
            text=str(prm.get("text") or ""),
            submit=bool(prm.get("submit", False)),
            confirmed=bool(prm.get("confirmed", False)),
            context=context,
        )
    if act == "scroll":
        return scroll(direction=str(prm.get("direction") or "down"), amount=int(prm.get("amount", 600)), context=context)
    if act == "read_page":
        return read_page(max_chars=int(prm.get("max_chars", 2800)), context=context)
    if act == "compare_prices":
        return compare_prices(product=str(prm.get("product") or prm.get("query") or ""), context=context)
    if act == "close_browser":
        return close_browser(context=context)
    return {"ok": False, "error": f"Unknown browser_skill action: {act}"}
