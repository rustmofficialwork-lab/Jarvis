"""Multi-provider LLM router with auto-fallback, retries, cache, and usage stats.

Supports:
- Google Gemini (google-genai SDK v1 + stdlib HTTPS REST fallback)
- Groq Cloud (groq SDK + OpenAI-compatible REST fallback)
- OpenAI (openai SDK responses.create + REST fallback)
- Ollama / Local OpenAI-compatible server
- Deterministic Offline Fallback (zero-crash even with zero keys or internet)
"""
from __future__ import annotations

import base64
import json
import re
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from config import JarvisConfig
from core.cache import PromptCache


@dataclass
class LLMResponse:
    text: str
    provider: str
    model: str
    cached: bool = False
    latency_ms: float = 0.0
    estimated_cost_usd: float = 0.0
    error: str = ""


def _approx_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def _extract_openai_response_text(data: dict) -> str:
    """Extract text from OpenAI /v1/responses payloads (output_text or nested output array)."""
    if not isinstance(data, dict):
        return ""
    out_text = data.get("output_text")
    if isinstance(out_text, str) and out_text.strip():
        return out_text.strip()
    chunks: List[str] = []
    for item in data.get("output") or []:
        if not isinstance(item, dict):
            continue
        for c in item.get("content") or []:
            if isinstance(c, dict) and c.get("type") in {"output_text", "text"}:
                txt = c.get("text")
                if isinstance(txt, str):
                    chunks.append(txt)
    return "".join(chunks).strip()


def _http_json(url: str, payload: dict, headers: dict, timeout: int = 30) -> dict:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


class LLMRouter:
    def __init__(self, config: JarvisConfig, cache: Optional[PromptCache] = None):
        self.config = config
        self.cache = cache
        self.usage_path = config.data_dir / "usage_stats.json"
        self._lock = threading.Lock()
        self._cooldowns: Dict[str, float] = {}
        self.usage = self._load_usage()

    def _load_usage(self) -> Dict[str, object]:
        if not self.usage_path.exists():
            return {"total_calls": 0, "providers": {}, "estimated_cost_usd": 0.0}
        try:
            data = json.loads(self.usage_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, json.JSONDecodeError):
            pass
        return {"total_calls": 0, "providers": {}, "estimated_cost_usd": 0.0}

    def _record_usage(self, provider: str, model: str, prompt: str, response: str, cost: float) -> None:
        with self._lock:
            try:
                total_calls = int(self.usage.get("total_calls", 0))
            except (TypeError, ValueError):
                total_calls = 0
            try:
                est_cost = float(self.usage.get("estimated_cost_usd", 0.0))
            except (TypeError, ValueError):
                est_cost = 0.0
            self.usage["total_calls"] = total_calls + 1
            self.usage["estimated_cost_usd"] = round(est_cost + cost, 6)
            provs = self.usage.get("providers")
            if not isinstance(provs, dict):
                provs = {}
                self.usage["providers"] = provs
            p_entry = provs.get(provider)
            if not isinstance(p_entry, dict):
                p_entry = {"calls": 0, "tokens_est": 0, "last_model": model}
                provs[provider] = p_entry
            p_entry["calls"] = int(p_entry.get("calls", 0)) + 1
            p_entry["tokens_est"] = int(p_entry.get("tokens_est", 0)) + _approx_tokens(prompt) + _approx_tokens(response)
            p_entry["last_model"] = model
            try:
                self.usage_path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.usage_path.with_suffix(".tmp")
                tmp.write_text(json.dumps(self.usage, indent=2), encoding="utf-8")
                tmp.replace(self.usage_path)
            except OSError:
                pass

    def _is_cooling_down(self, provider: str) -> bool:
        return time.time() < self._cooldowns.get(provider, 0.0)

    def _set_cooldown(self, provider: str, seconds: float = 45.0) -> None:
        self._cooldowns[provider] = time.time() + seconds

    def _estimate_cost(self, provider: str, prompt: str, output: str) -> float:
        in_tok = _approx_tokens(prompt) / 1_000_000.0
        out_tok = _approx_tokens(output) / 1_000_000.0
        rates = {
            "gemini": (1.50, 7.50),
            "groq": (0.17, 0.36),
            "openai": (1.00, 5.00),
            "ollama": (0.0, 0.0),
            "offline": (0.0, 0.0),
        }
        ri, ro = rates.get(provider, (0.0, 0.0))
        return round(in_tok * ri + out_tok * ro, 6)

    def generate(
        self,
        prompt: str,
        system: str = "",
        tier: str = "fast",
        use_cache: bool = True,
        temperature: float = 0.4,
        max_tokens: int = 1200,
    ) -> LLMResponse:
        cache_key = ""
        if self.cache and use_cache:
            cache_key = self.cache.make_key(prompt, system, tier)
            hit = self.cache.get(cache_key)
            if hit is not None:
                return LLMResponse(text=hit, provider="cache", model="sqlite-cache", cached=True, latency_ms=0.5)

        errors: List[str] = []
        seen_providers: set[str] = set()
        for provider in self.config.provider_order:
            if provider in seen_providers:
                continue
            seen_providers.add(provider)
            if provider == "offline":
                continue
            if self._is_cooling_down(provider):
                continue
            if provider == "gemini" and not self.config.gemini_api_key:
                continue
            if provider == "groq" and not self.config.groq_api_key:
                continue
            if provider == "openai" and not self.config.openai_api_key:
                continue

            start = time.perf_counter()
            try:
                text, model = self._call_with_retry(provider, prompt, system, tier, temperature, max_tokens)
                latency = (time.perf_counter() - start) * 1000.0
                if text:
                    cost = self._estimate_cost(provider, prompt + system, text)
                    if self.cache and use_cache and cache_key:
                        self.cache.set(cache_key, text, provider=provider)
                    self._record_usage(provider, model, prompt + system, text, cost)
                    return LLMResponse(
                        text=text,
                        provider=provider,
                        model=model,
                        cached=False,
                        latency_ms=round(latency, 1),
                        estimated_cost_usd=cost,
                    )
            except Exception as exc:
                err_str = f"{provider}: {exc}"
                errors.append(err_str)
                if "429" in str(exc) or "rate" in str(exc).lower() or "quota" in str(exc).lower():
                    self._set_cooldown(provider, 60.0)
                else:
                    self._set_cooldown(provider, 20.0)

        fallback_text = self._offline_response(prompt)
        self._record_usage("offline", "local-rule-engine", prompt, fallback_text, 0.0)
        return LLMResponse(
            text=fallback_text,
            provider="offline",
            model="local-rule-engine",
            cached=False,
            latency_ms=1.0,
            error="; ".join(errors)[:400],
        )

    def _call_with_retry(
        self,
        provider: str,
        prompt: str,
        system: str,
        tier: str,
        temperature: float,
        max_tokens: int,
    ) -> tuple[str, str]:
        last_exc: Optional[Exception] = None
        for attempt in range(2):
            try:
                if provider == "gemini":
                    return self._call_gemini(prompt, system, tier, temperature, max_tokens)
                if provider == "groq":
                    return self._call_groq(prompt, system, tier, temperature, max_tokens)
                if provider == "openai":
                    return self._call_openai(prompt, system, tier, temperature, max_tokens)
                if provider == "ollama":
                    return self._call_ollama(prompt, system, temperature, max_tokens)
                raise ValueError(f"Unknown provider: {provider}")
            except Exception as exc:
                last_exc = exc
                if attempt == 0:
                    time.sleep(0.4)
        raise last_exc or RuntimeError(f"{provider} call failed")

    def _call_gemini(self, prompt: str, system: str, tier: str, temperature: float, max_tokens: int) -> tuple[str, str]:
        model = self.config.gemini_pro_model if tier == "pro" else self.config.gemini_fast_model
        try:
            from google import genai  # type: ignore
            from google.genai import types  # type: ignore

            http_opts = types.HttpOptions(api_version=self.config.gemini_api_version or "v1")
            client = genai.Client(api_key=self.config.gemini_api_key, http_options=http_opts)
            try:
                cfg = types.GenerateContentConfig(
                    system_instruction=system or None,
                    temperature=temperature,
                    max_output_tokens=max_tokens,
                )
                resp = client.models.generate_content(model=model, contents=prompt, config=cfg)
                return (getattr(resp, "text", "") or "").strip(), model
            finally:
                if hasattr(client, "close"):
                    client.close()
        except ImportError:
            ver = self.config.gemini_api_version or "v1"
            url = f"https://generativelanguage.googleapis.com/{ver}/models/{model}:generateContent"
            payload: dict = {
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
            }
            if system:
                payload["systemInstruction"] = {"parts": [{"text": system}]}
            data = _http_json(url, payload, {"x-goog-api-key": self.config.gemini_api_key})
            cands = data.get("candidates") or []
            if not cands:
                return "", model
            parts = (cands[0].get("content") or {}).get("parts") or []
            text = "".join(str(p.get("text", "")) for p in parts).strip()
            return text, model

    def _call_groq(self, prompt: str, system: str, tier: str, temperature: float, max_tokens: int) -> tuple[str, str]:
        model = self.config.groq_pro_model if tier == "pro" else self.config.groq_fast_model
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        try:
            from groq import Groq  # type: ignore
            client = Groq(api_key=self.config.groq_api_key)
            resp = client.chat.completions.create(
                model=model,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
            )
            return (resp.choices[0].message.content or "").strip(), model
        except ImportError:
            url = "https://api.groq.com/openai/v1/chat/completions"
            data = _http_json(
                url,
                {"model": model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens},
                {"Authorization": f"Bearer {self.config.groq_api_key}"},
            )
            choices = data.get("choices") or []
            if not choices:
                return "", model
            return str((choices[0].get("message") or {}).get("content", "")).strip(), model

    def _call_openai(self, prompt: str, system: str, tier: str, temperature: float, max_tokens: int) -> tuple[str, str]:
        model = self.config.openai_pro_model if tier == "pro" else self.config.openai_fast_model
        try:
            from openai import OpenAI  # type: ignore
            client = OpenAI(api_key=self.config.openai_api_key)
            if hasattr(client, "responses"):
                kwargs: dict = {
                    "model": model,
                    "input": prompt,
                    "max_output_tokens": max_tokens,
                }
                if system:
                    kwargs["instructions"] = system
                resp = client.responses.create(**kwargs)
                return (getattr(resp, "output_text", "") or "").strip(), model
            messages = ([{"role": "system", "content": system}] if system else []) + [
                {"role": "user", "content": prompt}
            ]
            resp = client.chat.completions.create(
                model=model,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
            )
            return (resp.choices[0].message.content or "").strip(), model
        except ImportError:
            url = "https://api.openai.com/v1/responses"
            payload: dict = {"model": model, "input": prompt, "max_output_tokens": max_tokens}
            if system:
                payload["instructions"] = system
            data = _http_json(url, payload, {"Authorization": f"Bearer {self.config.openai_api_key}"})
            return _extract_openai_response_text(data), model

    def _call_ollama(self, prompt: str, system: str, temperature: float, max_tokens: int) -> tuple[str, str]:
        base = self.config.ollama_base_url.rstrip("/")
        url = f"{base}/chat/completions"
        messages = ([{"role": "system", "content": system}] if system else []) + [
            {"role": "user", "content": prompt}
        ]
        data = _http_json(
            url,
            {"model": self.config.ollama_model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens},
            {},
            timeout=10,
        )
        choices = data.get("choices") or []
        if not choices:
            return "", self.config.ollama_model
        return str((choices[0].get("message") or {}).get("content", "")).strip(), self.config.ollama_model

    def analyze_image(self, image_path: Path, prompt: str) -> LLMResponse:
        """Multimodal screen vision via Gemini or OpenAI when keys exist."""
        img_p = Path(image_path)
        try:
            img_bytes = img_p.read_bytes()
        except OSError as exc:
            return LLMResponse(text="", provider="offline", model="local-rule-engine", error=f"Image read failed: {exc}")
        mime_map = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif", ".png": "image/png"}
        mime_type = mime_map.get(img_p.suffix.lower(), "image/png")
        b64 = base64.b64encode(img_bytes).decode("ascii")
        errors: List[str] = []

        if self.config.gemini_api_key:
            model = self.config.gemini_fast_model
            ver = self.config.gemini_api_version or "v1"
            try:
                url = f"https://generativelanguage.googleapis.com/{ver}/models/{model}:generateContent"
                payload = {
                    "contents": [
                        {
                            "role": "user",
                            "parts": [
                                {"text": prompt},
                                {"inlineData": {"mimeType": mime_type, "data": b64}},
                            ],
                        }
                    ]
                }
                data = _http_json(url, payload, {"x-goog-api-key": self.config.gemini_api_key}, timeout=40)
                parts = (((data.get("candidates") or [{}])[0]).get("content") or {}).get("parts") or []
                txt = "".join(str(p.get("text", "")) for p in parts).strip()
                if txt:
                    cost = self._estimate_cost("gemini", prompt, txt)
                    self._record_usage("gemini", model, prompt, txt, cost)
                    return LLMResponse(text=txt, provider="gemini", model=model, estimated_cost_usd=cost)
            except Exception as exc:
                errors.append(f"gemini: {exc}")

        if self.config.openai_api_key:
            model = self.config.openai_fast_model
            try:
                url = "https://api.openai.com/v1/responses"
                payload = {
                    "model": model,
                    "input": [
                        {
                            "role": "user",
                            "content": [
                                {"type": "input_text", "text": prompt},
                                {"type": "input_image", "image_url": f"data:{mime_type};base64,{b64}"},
                            ],
                        }
                    ],
                }
                data = _http_json(url, payload, {"Authorization": f"Bearer {self.config.openai_api_key}"}, timeout=40)
                txt = _extract_openai_response_text(data)
                if txt:
                    cost = self._estimate_cost("openai", prompt, txt)
                    self._record_usage("openai", model, prompt, txt, cost)
                    return LLMResponse(text=txt, provider="openai", model=model, estimated_cost_usd=cost)
            except Exception as exc:
                errors.append(f"openai: {exc}")

        if errors:
            return LLMResponse(text="", provider="offline", model="local-rule-engine", error="; ".join(errors)[:400])

        return LLMResponse(
            text="Screen captured, lekin vision analysis ke liye GEMINI_API_KEY ya OPENAI_API_KEY .env mein add karein.",
            provider="offline",
            model="local-rule-engine",
        )

    @staticmethod
    def _offline_response(prompt: str) -> str:
        low = prompt.lower()
        if re.search(r"\b(?:hello|hi|hey|namaste|salam)\b", low):
            return "Hello! Main Offline Reflex mode mein online hoon — apps, files, timers, knowledge search, aur project builder bina API key ke bhi chal sakte hain."
        if re.search(r"\b(?:who are you|kaun ho|tum kaun)\b", low):
            return "Main JARVIS v4 hoon — self-healing, multi-agent voice assistant."
        return (
            "Abhi koi cloud LLM API key configured nahi hai ya internet offline hai. "
            "Basic system commands, file tools, timers, knowledge search, Time-Machine undo, aur starter Builder templates offline ready hain. "
            "Full AI power ke liye .env mein GEMINI_API_KEY, GROQ_API_KEY, ya OPENAI_API_KEY add karein."
        )
