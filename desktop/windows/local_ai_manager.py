"""Small, local-only Ollama model catalogue and installer for JARVIS."""
from __future__ import annotations

import json
import urllib.error
import urllib.request

OLLAMA_BASE = "http://127.0.0.1:11435"
DEFAULT_MODEL = "qwen3.5:2b"

# Keep this allowlist aligned with the official Ollama library tags. Sizes are
# approximate download sizes; actual RAM use also includes the runtime and context.
MODEL_CATALOG = {
    "qwen3.5:2b": {
        "name": "Qwen 3.5 2B",
        "size": "about 2.7–3.1 GB",
        "description": "Recommended lightweight default for multilingual chat, reasoning and everyday JARVIS tasks.",
        "recommended": True,
    },
    "gemma4:e2b": {
        "name": "Gemma 4 E2B",
        "size": "about 4.6–7.5 GB",
        "description": "Compact multimodal model with strong reasoning; heavier download and memory use.",
        "recommended": False,
    },
    "ministral-3:3b": {
        "name": "Ministral 3 3B",
        "size": "about 3.0 GB",
        "description": "Edge-focused multilingual model with vision and tool-use support.",
        "recommended": False,
    },
}
MAX_RESPONSE_BYTES = 2_000_000

# Exact tags used by previous JARVIS releases. Cleanup is opt-in and never
# deletes arbitrary user-installed Ollama models.
RETIRED_JARVIS_MODELS = frozenset({
    "qwen3.5:4b",
    "qwen3:4b",
    "llama3.2:3b",
    "gemma3:1b",
})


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
        # Qwen3.5 defaults to reasoning mode. Keep the smoke test focused on
        # user-visible inference so a small output budget is not spent only
        # on hidden reasoning tokens.
        "think": False,
        "messages": [{"role": "user", "content": "Reply with exactly: JARVIS READY"}],
        "options": {"num_ctx": 1024, "num_predict": 64, "temperature": 0},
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


def remove_retired_models(opener=None, timeout=30.0) -> list[str]:
    """Delete only known retired JARVIS model tags; caller must obtain consent first."""
    opener = opener or _opener()
    installed = installed_models(opener=opener, timeout=timeout)
    targets = sorted(RETIRED_JARVIS_MODELS.intersection(installed))
    removed = []
    for model in targets:
        payload = json.dumps({"name": model}).encode("utf-8")
        request = urllib.request.Request(
            OLLAMA_BASE + "/api/delete", data=payload, method="DELETE",
            headers={"Content-Type": "application/json"},
        )
        try:
            with opener.open(request, timeout=timeout) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                raise RuntimeError("Ollama returned an unexpectedly large delete response.")
            # Ollama's DELETE /api/delete returns HTTP 200 with an empty body.
            # Some compatible builds may return a JSON status object instead.
            if raw.strip():
                body = json.loads(raw.decode("utf-8"))
                if isinstance(body, dict) and body.get("error"):
                    raise RuntimeError(str(body["error"]))
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError, ValueError, UnicodeDecodeError) as exc:
            raise RuntimeError("Could not remove retired JARVIS model {}: {}".format(model, exc)) from exc
        removed.append(model)
    remaining = RETIRED_JARVIS_MODELS.intersection(installed_models(opener=opener, timeout=timeout))
    if remaining:
        raise RuntimeError("Some retired JARVIS models are still installed: " + ", ".join(sorted(remaining)))
    return removed
