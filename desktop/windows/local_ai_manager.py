"""Small, local-only Ollama model catalogue and installer for JARVIS."""
from __future__ import annotations

import json
import urllib.error
import urllib.request

OLLAMA_BASE = "http://127.0.0.1:11435"
DEFAULT_MODEL = "qwen3.5:2b"
MODEL_CATALOG = {
    "qwen3.5:2b": {
        "name": "Qwen 3.5 2B",
        "size": "about 1.9 GB",
        "description": "Best lightweight all-round choice; multilingual chat and reasoning.",
        "recommended": True,
    },
    "qwen3:4b": {
        "name": "Qwen 3 4B",
        "size": "about 2.5 GB",
        "description": "Stronger general reasoning; needs more RAM and runs slower.",
        "recommended": False,
    },
    "llama3.2:3b": {
        "name": "Llama 3.2 3B",
        "size": "about 2.0 GB",
        "description": "Compact general chat model; multilingual ability varies by language.",
        "recommended": False,
    },
    "gemma3:1b": {
        "name": "Gemma 3 1B",
        "size": "about 0.8 GB",
        "description": "Smallest download; useful on lower-memory PCs, less capable on complex tasks.",
        "recommended": False,
    },
}
MAX_RESPONSE_BYTES = 2_000_000


def selected_model(settings: dict | None) -> str:
    value = settings.get("ai_model") if isinstance(settings, dict) else None
    return value if isinstance(value, str) and value in MODEL_CATALOG else DEFAULT_MODEL


def _opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _read_json(response, limit=MAX_RESPONSE_BYTES):
    raw = response.read(limit + 1)
    if len(raw) > limit:
        raise RuntimeError("Ollama returned an unexpectedly large response.")
    return json.loads(raw.decode("utf-8"))


def installed_models(opener=None, timeout=5.0) -> set[str]:
    opener = opener or _opener()
    request = urllib.request.Request(OLLAMA_BASE + "/api/tags")
    try:
        with opener.open(request, timeout=timeout) as response:
            body = _read_json(response)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RuntimeError("Local Ollama is not running. JARVIS will try to start it automatically.") from exc
    models = body.get("models") if isinstance(body, dict) else None
    if not isinstance(models, list):
        raise RuntimeError("Ollama returned an invalid model list.")
    return {
        str(item.get("name", "")).removesuffix(":latest")
        for item in models if isinstance(item, dict) and item.get("name")
    }


def pull_model(model: str, progress=None, opener=None, timeout=60.0) -> None:
    if model not in MODEL_CATALOG:
        raise ValueError("This model is not in the JARVIS approved model list.")
    opener = opener or _opener()
    payload = json.dumps({"name": model, "stream": True}).encode("utf-8")
    request = urllib.request.Request(
        OLLAMA_BASE + "/api/pull", data=payload, method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with opener.open(request, timeout=timeout) as response:
            for raw_line in response:
                if not raw_line.strip():
                    continue
                try:
                    item = json.loads(raw_line.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise RuntimeError("Ollama sent invalid model-download progress data.") from exc
                if not isinstance(item, dict):
                    raise RuntimeError("Ollama sent an invalid model-download status.")
                if item.get("error"):
                    raise RuntimeError(str(item["error"])[:500])
                if callable(progress):
                    progress(item)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RuntimeError("Model download failed. Check the internet connection and retry; partial data is managed by Ollama.") from exc
    if model not in installed_models(opener=opener, timeout=timeout):
        raise RuntimeError("Ollama finished the download but the model is not listed as installed.")


def verify_model(model: str, opener=None, timeout=180.0) -> str:
    if model not in MODEL_CATALOG:
        raise ValueError("This model is not in the JARVIS approved model list.")
    opener = opener or _opener()
    payload = json.dumps({
        "model": model, "stream": False,
        "messages": [{"role": "user", "content": "Reply with exactly: JARVIS READY"}],
        "options": {"num_ctx": 1024, "num_predict": 24, "temperature": 0},
    }).encode("utf-8")
    request = urllib.request.Request(
        OLLAMA_BASE + "/api/chat", data=payload, method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with opener.open(request, timeout=timeout) as response:
            body = _read_json(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise RuntimeError("Selected model is not installed yet.") from exc
        raise RuntimeError(f"Ollama inference failed (HTTP {exc.code}).") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RuntimeError("Ollama inference did not complete. Try again after closing other apps.") from exc
    message = body.get("message") if isinstance(body, dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError("The selected model returned an empty response.")
    return content.strip()
