"""Cloud API provider metadata and connection testing (single source of truth)."""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Dict

PROVIDERS: Dict[str, Dict[str, str]] = {
    "Cerebras": {
        "id": "cerebras",
        "key_attr": "cerebras_api_key",
        "model_attr": "cerebras_model",
        "model_env": "CEREBRAS_MODEL",
        "env": "CEREBRAS_API_KEY",
        "endpoint": "https://api.cerebras.ai/v1/models",
        "kind": "bearer",
        "role": "Ultra-fast inference",
    },
    "Groq": {
        "id": "groq",
        "key_attr": "groq_api_key",
        "model_attr": "groq_fast_model",
        "model_env": "GROQ_FAST_MODEL",
        "pro_model_attr": "groq_pro_model",
        "pro_model_env": "GROQ_PRO_MODEL",
        "env": "GROQ_API_KEY",
        "endpoint": "https://api.groq.com/openai/v1/models",
        "kind": "bearer",
        "role": "Low-latency voice & chat",
    },
    "Gemini": {
        "id": "gemini",
        "key_attr": "gemini_api_key",
        "model_attr": "gemini_fast_model",
        "model_env": "GEMINI_FAST_MODEL",
        "pro_model_attr": "gemini_pro_model",
        "pro_model_env": "GEMINI_PRO_MODEL",
        "env": "GEMINI_API_KEY",
        "endpoint": "https://generativelanguage.googleapis.com/v1/models",
        "kind": "gemini",
        "role": "Multimodal vision & reasoning",
    },
    "OpenRouter": {
        "id": "openrouter",
        "key_attr": "openrouter_api_key",
        "model_attr": "openrouter_model",
        "model_env": "OPENROUTER_MODEL",
        "env": "OPENROUTER_API_KEY",
        "endpoint": "https://openrouter.ai/api/v1/models",
        "kind": "bearer",
        "role": "Multi-model fallback hub",
    },
    "NVIDIA": {
        "id": "nvidia",
        "key_attr": "nvidia_api_key",
        "model_attr": "nvidia_model",
        "model_env": "NVIDIA_MODEL",
        "env": "NVIDIA_API_KEY",
        "endpoint": "https://integrate.api.nvidia.com/v1/models",
        "kind": "bearer",
        "role": "NVIDIA NIM hosted models",
    },
}


def check_provider_connection(
    provider: str,
    api_key: str,
    timeout: int = 10,
    gemini_api_version: str = "v1",
    model: str = "",
) -> tuple[bool, str]:
    """Verify credentials by making a tiny real generation request with the selected model."""
    meta = PROVIDERS.get(provider)
    if not meta:
        return False, f"Unknown provider: {provider}"
    clean_key = (api_key or "").strip()
    if not clean_key:
        return False, "No API key saved"
    model_id = (model or "").strip()
    if not model_id:
        return False, "No model selected"

    headers = {"Accept": "application/json", "User-Agent": "JARVIS-Desktop/5.9.1"}
    if meta["kind"] == "gemini":
        version = (gemini_api_version or "v1").strip()
        endpoint = f"https://generativelanguage.googleapis.com/{version}/models/{model_id}:generateContent"
        headers["x-goog-api-key"] = clean_key
        payload = {
            "contents": [{"role": "user", "parts": [{"text": "Reply with OK."}]}],
            "generationConfig": {"temperature": 0, "maxOutputTokens": 8},
        }
    else:
        endpoint = meta["endpoint"].rsplit("/models", 1)[0] + "/chat/completions"
        headers["Authorization"] = f"Bearer {clean_key}"
        payload = {
            "model": model_id,
            "messages": [{"role": "user", "content": "Reply with OK."}],
            "temperature": 0,
            "max_tokens": 8,
        }

    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
        if meta["kind"] == "gemini":
            candidates = data.get("candidates") or []
            parts = (candidates[0].get("content") or {}).get("parts") or [] if candidates else []
            answer = "".join(str(part.get("text", "")) for part in parts).strip()
        else:
            choices = data.get("choices") or []
            answer = str((choices[0].get("message") or {}).get("content", "")).strip() if choices else ""
        if not answer:
            return False, "API reached the model, but it returned an empty response"
        return True, f"API working · {model_id}"
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            body = json.loads(exc.read().decode("utf-8", errors="replace"))
            error = body.get("error", {}) if isinstance(body, dict) else {}
            detail = str(error.get("message") or error.get("status") or "") if isinstance(error, dict) else str(error)
        except (OSError, ValueError):
            pass
        detail = detail.replace(clean_key, "[redacted]")[:180]
        # If the specific model ID returned 400/404 (deprecated/unavailable on account),
        # still verify the API key directly against the provider's /models endpoint.
        if exc.code in (400, 404):
            try:
                models_url = meta["endpoint"]
                if meta["kind"] == "gemini":
                    models_url = f"https://generativelanguage.googleapis.com/{version}/models"
                m_req = urllib.request.Request(models_url, headers=headers, method="GET")
                with urllib.request.urlopen(m_req, timeout=timeout) as m_resp:
                    if getattr(m_resp, "status", 200) == 200:
                        return True, f"API key verified ({provider})"
            except Exception:
                pass
        return False, f"HTTP {exc.code}" + (f": {detail}" if detail else "")
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return False, f"Connection failed: {str(exc).replace(clean_key, '[redacted]')[:160]}"
