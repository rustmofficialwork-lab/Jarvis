"""Shared HTTP helper with optional httpx connection pooling and stdlib urllib fallback."""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from typing import Dict, Optional

USER_AGENT = "JARVIS-Desktop/5.9.1"

try:
    import httpx  # type: ignore
except ImportError:
    httpx = None  # type: ignore

_lock = threading.Lock()
_shared_client = None


def _get_httpx_client():
    """Return a lazily initialized thread-safe httpx Client when httpx is installed."""
    global _shared_client
    if httpx is None:
        return None
    if _shared_client is None:
        with _lock:
            if _shared_client is None:
                _shared_client = httpx.Client(
                    headers={"User-Agent": USER_AGENT},
                    follow_redirects=True,
                )
    return _shared_client


def http_backend_name() -> str:
    """Return active HTTP backend identifier."""
    return "httpx" if httpx is not None else "urllib"


def request_json(
    url: str,
    method: str = "GET",
    payload: Optional[dict] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 12.0,
) -> dict:
    """Send an HTTP request and decode a JSON response dict."""
    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json", **(headers or {})}
    body_bytes = json.dumps(payload).encode("utf-8") if payload is not None else None
    if body_bytes is not None:
        hdrs.setdefault("Content-Type", "application/json")

    client = _get_httpx_client()
    if client is not None and method.upper() in {"GET", "POST"}:
        resp = client.request(method.upper(), url, content=body_bytes, headers=hdrs, timeout=timeout)
        if resp.status_code >= 400:
            raise urllib.error.HTTPError(url, resp.status_code, resp.reason_phrase, hdrs, None)
        return resp.json() if resp.content else {}

    req = urllib.request.Request(url, data=body_bytes, headers=hdrs, method=method.upper())
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    return json.loads(raw) if raw.strip() else {}


def request_text(
    url: str,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 12.0,
) -> str:
    """Fetch a webpage or text endpoint via GET."""
    hdrs = {"User-Agent": USER_AGENT, **(headers or {})}
    client = _get_httpx_client()
    if client is not None:
        resp = client.get(url, headers=hdrs, timeout=timeout)
        resp.raise_for_status()
        return resp.text
    req = urllib.request.Request(url, headers=hdrs, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")
