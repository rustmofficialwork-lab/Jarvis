"""Cloud API language-model routing and response accounting.

LLMRouter owns provider priority, bounded requests, cooldowns, cache access,
usage estimates, multimodal screen analysis, and deterministic offline fallback.
Feature modules should call this router rather than provider HTTP endpoints directly.
"""
from __future__ import annotations

import base64
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from config import JarvisConfig
from core.cache import PromptCache


@dataclass
class LLMResponse:
    """Represent model output together with provider, latency, cost, and error metadata."""
    text: str
    provider: str
    model: str
    cached: bool = False
    latency_ms: float = 0.0
    estimated_cost_usd: float = 0.0
    error: str = ""
    task_type: str = "simple"


def _approx_tokens(text: str) -> int:
    """Estimate token count for lightweight usage and cost reporting."""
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



PRIMARY_CLOUD_PROVIDERS = ("cerebras", "groq", "gemini", "openrouter", "nvidia")

TASK_TYPES = ("simple", "reasoning", "coding", "research", "tool_execution", "local_offline")

# Preferred ordering hints per task type; only reorders providers already present
# in JarvisConfig.provider_order (never adds unconfigured or disabled providers).
TASK_PROVIDER_AFFINITY: Dict[str, tuple[str, ...]] = {
    "simple": ("cerebras", "groq", "gemini", "openrouter", "nvidia"),
    "reasoning": ("gemini", "openrouter", "nvidia", "groq", "cerebras"),
    "coding": ("gemini", "openrouter", "cerebras", "groq", "nvidia"),
    "research": ("gemini", "groq", "openrouter", "cerebras", "nvidia"),
    "tool_execution": ("groq", "cerebras", "gemini", "openrouter", "nvidia"),
    "local_offline": (),
}

TASK_TIMEOUT_SEC: Dict[str, int] = {
    "simple": 8,
    "tool_execution": 8,
    "research": 12,
    "coding": 15,
    "reasoning": 15,
    "local_offline": 12,
}

PROVIDER_HEALTH_ENDPOINTS: Dict[str, tuple[str, str]] = {
    "cerebras": ("https://api.cerebras.ai/v1/models", "bearer"),
    "groq": ("https://api.groq.com/openai/v1/models", "bearer"),
    "gemini": ("https://generativelanguage.googleapis.com/{ver}/models", "gemini"),
    "openrouter": ("https://openrouter.ai/api/v1/models", "bearer"),
    "nvidia": ("https://integrate.api.nvidia.com/v1/models", "bearer"),
}


def _format_http_error(exc: BaseException) -> str:
    """Turn raw network/HTTP errors into concise, secret-free human-readable messages."""
    if isinstance(exc, urllib.error.HTTPError):
        code = exc.code
        if code == 401:
            return "Invalid API key (HTTP 401)"
        if code == 403:
            return "Access denied (HTTP 403)"
        if code == 404:
            return "Model or endpoint not found (HTTP 404)"
        if code == 429:
            return "Rate limit or quota exceeded (HTTP 429)"
        if code >= 500:
            return f"Provider server error (HTTP {code})"
        return f"HTTP {code}"
    if isinstance(exc, TimeoutError):
        return "Request timed out"
    low = str(exc).lower()
    if "timed out" in low or "timeout" in low:
        return "Request timed out"
    if "name or service not known" in low or "getaddrinfo" in low:
        return "DNS / network unreachable"
    return str(exc)[:120]


def _http_json(url: str, payload: dict, headers: dict, timeout: int = 30) -> dict:
    """POST a JSON payload and decode the JSON response within the supplied timeout."""
    body = json.dumps(payload).encode("utf-8")
    req_headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "JARVIS-Desktop/5.9.1",
        **headers,
    }
    req = urllib.request.Request(
        url,
        data=body,
        headers=req_headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


class LLMRouter:
    """Route generation and image-analysis requests across configured model providers."""
    def __init__(self, config: JarvisConfig, cache: Optional[PromptCache] = None):
        """Initialize provider state, usage accounting, cooldowns, and optional response cache."""
        self.config = config
        self.cache = cache
        self.usage_path = config.data_dir / "usage_stats.json"
        self._lock = threading.Lock()
        self._cooldowns: Dict[str, float] = {}
        self._health: Dict[str, Dict[str, object]] = {}
        self._latency_ms: Dict[str, float] = {}
        self.last_provider: str = ""
        self.last_latency_ms: float = 0.0
        self.last_fallback_reason: str = ""
        self._stats: Dict[str, Dict[str, object]] = {}
        self.usage = self._load_usage()

    def _load_usage(self) -> Dict[str, object]:
        """Load persisted usage counters, returning empty counters for missing or invalid data."""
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
        """Update provider usage counters and persist them with an atomic file replacement."""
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
        """Check whether a provider is temporarily excluded after a failed request."""
        return time.time() < self._cooldowns.get(provider, 0.0)

    def _set_cooldown(self, provider: str, seconds: float = 45.0) -> None:
        """Temporarily skip a provider before the next fallback attempt."""
        self._cooldowns[provider] = time.time() + seconds

    def reload_config(self, config: JarvisConfig) -> None:
        """Apply updated settings/keys live and clear stale cooldowns."""
        with self._lock:
            self.config = config
            self._cooldowns.clear()
            self._health.clear()

    def _provider_key(self, provider: str) -> str:
        attr_map = {
            "cerebras": "cerebras_api_key",
            "groq": "groq_api_key",
            "gemini": "gemini_api_key",
            "openrouter": "openrouter_api_key",
            "nvidia": "nvidia_api_key",
            "openai": "openai_api_key",
        }
        attr = attr_map.get(provider)
        return str(getattr(self.config, attr, "") or "").strip() if attr else ""

    def _provider_model(self, provider: str, tier: str = "fast") -> str:
        if provider == "cerebras":
            return self.config.cerebras_model
        if provider == "groq":
            return self.config.groq_pro_model if tier == "pro" else self.config.groq_fast_model
        if provider == "gemini":
            return self.config.gemini_pro_model if tier == "pro" else self.config.gemini_fast_model
        if provider == "openrouter":
            return self.config.openrouter_model
        if provider == "nvidia":
            return self.config.nvidia_model
        if provider == "openai":
            return self.config.openai_pro_model if tier == "pro" else self.config.openai_fast_model
        return "local-rule-engine"

    def health_check(self, provider: str, api_key: Optional[str] = None, timeout: int = 8) -> Dict[str, object]:
        """Run a lightweight authenticated health check for one provider without generating tokens."""
        prov = provider.strip().lower()
        t0 = time.perf_counter()
        if prov not in PROVIDER_HEALTH_ENDPOINTS:
            return {"ok": False, "status": "unsupported", "latency_ms": None, "detail": f"Unknown provider: {prov}", "model": ""}

        key = (api_key if api_key is not None else self._provider_key(prov)).strip()
        if not key:
            info = {"ok": False, "status": "not_configured", "latency_ms": None, "detail": "No API key saved", "model": self._provider_model(prov)}
            with self._lock:
                self._health[prov] = {**info, "checked_at": time.time()}
            return info

        url_tmpl, kind = PROVIDER_HEALTH_ENDPOINTS[prov]
        url = url_tmpl.format(ver=self.config.gemini_api_version or "v1")
        headers = {"Accept": "application/json", "User-Agent": "JARVIS-Desktop/5"}
        if kind == "gemini":
            headers["x-goog-api-key"] = key
        else:
            headers["Authorization"] = f"Bearer {key}"
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                ok = 200 <= resp.status < 300
                ms = round((time.perf_counter() - t0) * 1000.0, 1)
                detail = "API key verified" if ok else f"HTTP {resp.status}"
                info = {"ok": ok, "status": "active" if ok else "inactive", "latency_ms": ms, "detail": detail, "model": self._provider_model(prov)}
                if ok:
                    self._cooldowns.pop(prov, None)
        except Exception as exc:
            ms = round((time.perf_counter() - t0) * 1000.0, 1)
            info = {"ok": False, "status": "inactive", "latency_ms": ms, "detail": _format_http_error(exc), "model": self._provider_model(prov)}
        with self._lock:
            self._health[prov] = {**info, "checked_at": time.time()}
        return info

    @staticmethod
    def classify_request(prompt: str, tier: str = "fast") -> str:
        """Classify a prompt into a routing task category without calling any API."""
        low = (prompt or "").strip().lower()
        if re.search(r"\b(?:offline|local only|without internet|no internet|bina internet)\b", low):
            return "local_offline"
        if re.search(r"\b(?:code|coding|python|javascript|typescript|sql|bug|debug|traceback|refactor|function|class|api|script|regex)\b", low):
            return "coding"
        if re.search(r"\b(?:research|search|latest|news|compare|sources|browse|verify|check online|web)\b", low):
            return "research"
        if re.search(r"\b(?:json|tool|skill|action|execute|run command|params)\b", low):
            return "tool_execution"
        if tier == "pro" or re.search(r"\b(?:analyze|architecture|design|plan|strategy|prove|derive|step by step|why does|trade-?off|compare)\b", low):
            return "reasoning"
        return "simple"

    def _task_timeout(self, task_type: str, provider: str) -> int:
        """Return bounded request timeout tailored to task type and provider."""
        return TASK_TIMEOUT_SEC.get(task_type, 8)

    @staticmethod
    def _validate_response(text: str) -> bool:
        """Reject empty or whitespace-only responses before returning or caching."""
        return isinstance(text, str) and bool(text.strip())

    def _record_telemetry(self, provider: str, ok: bool, latency_ms: Optional[float] = None, error: str = "") -> None:
        """Update thread-safe rolling latency and health telemetry for one provider."""
        with self._lock:
            entry = self._stats.get(provider)
            if not isinstance(entry, dict):
                entry = {
                    "success_count": 0,
                    "failure_count": 0,
                    "consecutive_failures": 0,
                    "last_latency_ms": None,
                    "avg_latency_ms": None,
                    "last_error": "",
                }
                self._stats[provider] = entry
            if ok:
                entry["success_count"] = int(entry["success_count"]) + 1
                entry["consecutive_failures"] = 0
                entry["last_error"] = ""
                if latency_ms is not None:
                    lat = round(float(latency_ms), 1)
                    entry["last_latency_ms"] = lat
                    prev = entry["avg_latency_ms"]
                    entry["avg_latency_ms"] = round(lat if prev is None else (0.7 * float(prev) + 0.3 * lat), 1)
                    self._latency_ms[provider] = entry["avg_latency_ms"]
            else:
                entry["failure_count"] = int(entry["failure_count"]) + 1
                entry["consecutive_failures"] = int(entry["consecutive_failures"]) + 1
                entry["last_error"] = error[:160]

    def select_provider_order(self, task_type: str = "simple") -> List[str]:
        """Return provider fallback order tailored to task type and measured health/latency."""
        base_order = list(self.config.provider_order)
        if task_type == "local_offline":
            return ["offline"]

        affinity = TASK_PROVIDER_AFFINITY.get(task_type, ())
        affinity_rank = {p: idx for idx, p in enumerate(affinity)}
        base_rank = {p: idx for idx, p in enumerate(base_order)}

        def _sort_key(provider: str) -> tuple:
            if provider == "offline":
                return (3, 0, 0.0, base_rank.get(provider, 999))
            cooling = 1 if self._is_cooling_down(provider) else 0
            stat = self._stats.get(provider, {})
            avg_lat = stat.get("avg_latency_ms")
            # For simple tasks, prefer measured faster healthy providers over unmeasured ones.
            if task_type == "simple" and cooling == 0:
                if isinstance(avg_lat, (int, float)):
                    return (0, 0, float(avg_lat), base_rank.get(provider, 999))
                return (0, 1, float(affinity_rank.get(provider, 50)), base_rank.get(provider, 999))
            return (cooling, 0, float(affinity_rank.get(provider, 50)), base_rank.get(provider, 999))

        unique: List[str] = []
        seen: set[str] = set()
        for p in base_order:
            if p not in seen:
                seen.add(p)
                unique.append(p)
        return sorted(unique, key=_sort_key)

    def get_provider_status(self) -> Dict[str, Dict[str, object]]:
        """Return live status summary for the 5 primary cloud API providers."""
        now = time.time()
        out: Dict[str, Dict[str, object]] = {}
        for prov in PRIMARY_CLOUD_PROVIDERS:
            configured = bool(self._provider_key(prov))
            cooldown_rem = max(0.0, round(self._cooldowns.get(prov, 0.0) - now, 1))
            cached = self._health.get(prov, {})
            if not configured:
                status = "not_configured"
            elif cooldown_rem > 0:
                status = "cooldown"
            elif cached.get("status") in {"active", "inactive"}:
                status = str(cached["status"])
            else:
                status = "configured"
            out[prov] = {
                "configured": configured,
                "status": status,
                "model": self._provider_model(prov),
                "cooldown_remaining_sec": cooldown_rem,
                "latency_ms": self._latency_ms.get(prov) or cached.get("latency_ms"),
                "detail": str(cached.get("detail", "")),
                "success_count": int(self._stats.get(prov, {}).get("success_count", 0)),
                "failure_count": int(self._stats.get(prov, {}).get("failure_count", 0)),
                "consecutive_failures": int(self._stats.get(prov, {}).get("consecutive_failures", 0)),
                "last_error": str(self._stats.get(prov, {}).get("last_error", "")),
            }
        return out

    def last_call_summary(self) -> Dict[str, object]:
        """Return provider, latency, and fallback reason for the most recent generation."""
        return {
            "provider": self.last_provider,
            "latency_ms": self.last_latency_ms,
            "fallback_reason": self.last_fallback_reason,
        }

    def _estimate_cost(self, provider: str, prompt: str, output: str) -> float:
        """Estimate request cost from approximate input/output token counts."""
        in_tok = _approx_tokens(prompt) / 1_000_000.0
        out_tok = _approx_tokens(output) / 1_000_000.0
        rates = {
            "cerebras": (0.10, 0.10),
            "gemini": (1.50, 7.50),
            "openrouter": (0.0, 0.0),
            "nvidia": (0.0, 0.0),
            "groq": (0.17, 0.36),
            "openai": (1.00, 5.00),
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
        task_type: Optional[str] = None,
    ) -> LLMResponse:
        """Generate text using task-aware provider routing, bounded fallback, cache, and offline response."""
        resolved_task = task_type if task_type in TASK_TYPES else self.classify_request(prompt, tier=tier)
        cache_key = ""
        if self.cache and use_cache:
            cache_key = self.cache.make_key(prompt, system, tier)
            hit = self.cache.get(cache_key)
            if hit is not None:
                return LLMResponse(
                    text=hit,
                    provider="cache",
                    model="sqlite-cache",
                    cached=True,
                    latency_ms=0.5,
                    task_type=resolved_task,
                )

        errors: List[str] = []
        seen_providers: set[str] = set()
        route_started = time.perf_counter()
        cloud_providers = {"cerebras", "groq", "gemini", "openrouter", "nvidia", "openai"}
        # Bound the entire cloud-provider fallback chain as well as each request.
        cloud_route_budget_sec = 24.0
        for provider in self.select_provider_order(resolved_task):
            if provider in seen_providers:
                continue
            seen_providers.add(provider)
            if provider == "offline":
                continue
            if provider in cloud_providers and (time.perf_counter() - route_started) >= cloud_route_budget_sec:
                errors.append(f"{provider}: skipped after cloud fallback time budget")
                continue
            if self._is_cooling_down(provider):
                continue
            if provider == "cerebras" and not self.config.cerebras_api_key:
                continue
            if provider == "gemini" and not self.config.gemini_api_key:
                continue
            if provider == "openrouter" and not self.config.openrouter_api_key:
                continue
            if provider == "nvidia" and not self.config.nvidia_api_key:
                continue
            if provider == "groq" and not self.config.groq_api_key:
                continue
            if provider == "openai" and not self.config.openai_api_key:
                continue

            start = time.perf_counter()
            try:
                req_timeout = self._task_timeout(resolved_task, provider)
                if provider in cloud_providers:
                    remaining_budget = cloud_route_budget_sec - (time.perf_counter() - route_started)
                    if remaining_budget <= 0:
                        errors.append(f"{provider}: skipped after cloud fallback time budget")
                        continue
                    req_timeout = min(req_timeout, max(1, int(remaining_budget)))
                text, model = self._call_with_retry(
                    provider, prompt, system, tier, temperature, max_tokens, timeout=req_timeout
                )
                latency = (time.perf_counter() - start) * 1000.0
                if self._validate_response(text):
                    cost = self._estimate_cost(provider, prompt + system, text)
                    if self.cache and use_cache and cache_key:
                        self.cache.set(cache_key, text, provider=provider)
                    self._record_usage(provider, model, prompt + system, text, cost)
                    self._record_telemetry(provider, ok=True, latency_ms=latency)
                    self._health[provider] = {
                        "ok": True,
                        "status": "active",
                        "latency_ms": round(latency, 1),
                        "detail": "OK",
                        "model": model,
                        "checked_at": time.time(),
                        "timeout_sec": req_timeout,
                    }
                    self.last_provider = provider
                    self.last_latency_ms = round(latency, 1)
                    self.last_fallback_reason = "; ".join(errors)[:300]
                    return LLMResponse(
                        text=text,
                        provider=provider,
                        model=model,
                        cached=False,
                        latency_ms=round(latency, 1),
                        estimated_cost_usd=cost,
                        task_type=resolved_task,
                    )
                friendly = "Empty response from provider"
                self._record_telemetry(provider, ok=False, error=friendly)
                errors.append(f"{provider}: {friendly}")
            except Exception as exc:
                friendly = _format_http_error(exc)
                err_str = f"{provider}: {friendly}"
                self._record_telemetry(provider, ok=False, error=friendly)
                self._health[provider] = {"ok": False, "status": "inactive", "latency_ms": None, "detail": friendly, "model": self._provider_model(provider, tier), "checked_at": time.time()}
                errors.append(err_str)
                if "429" in str(exc) or "rate" in str(exc).lower() or "quota" in str(exc).lower():
                    self._set_cooldown(provider, 60.0)
                else:
                    self._set_cooldown(provider, 20.0)

        if errors and self.config.configured_cloud_providers():
            detail = " | ".join(errors[:3])
            fallback_text = (
                f"API key save hai, par cloud call fail hua: {detail[:240]}. "
                "Dashboard > API Keys mein 'Test' daba kar key/model check karein."
            )
        else:
            fallback_text = self._offline_response(prompt)
        self._record_usage("offline", "local-rule-engine", prompt, fallback_text, 0.0)
        err_summary = "; ".join(errors)[:400]
        self.last_provider = "offline"
        self.last_latency_ms = 1.0
        self.last_fallback_reason = err_summary
        return LLMResponse(
            text=fallback_text,
            provider="offline",
            model="local-rule-engine",
            cached=False,
            latency_ms=1.0,
            error=err_summary,
            task_type=resolved_task,
        )

    def _stream_openai_compatible(
        self,
        provider: str,
        prompt: str,
        system: str,
        tier: str,
        temperature: float,
        max_tokens: int,
        timeout: int,
        on_sentence,
    ) -> tuple[str, str]:
        """Stream SSE chunks from Cerebras/Groq/OpenRouter/NVIDIA and emit completed sentences immediately."""
        if provider == "cerebras":
            api_key = self.config.cerebras_api_key
            model = self.config.cerebras_model
            url = "https://api.cerebras.ai/v1/chat/completions"
            headers = {"Authorization": f"Bearer {api_key}"}
        elif provider == "groq":
            api_key = self.config.groq_api_key
            model = self.config.groq_pro_model if tier == "pro" else self.config.groq_fast_model
            url = "https://api.groq.com/openai/v1/chat/completions"
            headers = {"Authorization": f"Bearer {api_key}"}
        elif provider == "openrouter":
            api_key = self.config.openrouter_api_key
            model = self.config.openrouter_model
            url = "https://openrouter.ai/api/v1/chat/completions"
            headers = {
                "Authorization": f"Bearer {api_key}",
                "HTTP-Referer": "https://github.com/rustmofficialwork-lab/Jarvis",
                "X-Title": "JARVIS Desktop",
            }
        elif provider == "nvidia":
            api_key = self.config.nvidia_api_key
            model = self.config.nvidia_model
            url = "https://integrate.api.nvidia.com/v1/chat/completions"
            headers = {"Authorization": f"Bearer {api_key}"}
        else:
            raise ValueError(f"SSE streaming unsupported for {provider}")

        messages = ([{"role": "system", "content": system}] if system else []) + [
            {"role": "user", "content": prompt}
        ]
        body = json.dumps({
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json", "Accept": "text/event-stream", "User-Agent": "JARVIS-Desktop/5.9.1", **headers},
            method="POST",
        )
        full_parts: List[str] = []
        buf = ""
        suppress_stream = False
        checked_start = False

        with urllib.request.urlopen(req, timeout=timeout) as resp:
            for raw_line in resp:
                line = raw_line.decode("utf-8", errors="ignore").strip()
                if not line or not line.startswith("data:"):
                    continue
                payload_str = line[5:].strip()
                if payload_str == "[DONE]":
                    break
                try:
                    chunk = json.loads(payload_str)
                except json.JSONDecodeError:
                    continue
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                delta = (choices[0].get("delta") or {}).get("content") or ""
                if not delta:
                    continue
                full_parts.append(delta)
                buf += delta
                if not checked_start and buf.strip():
                    checked_start = True
                    # Never speak raw JSON tool_call payloads aloud while streaming
                    if buf.lstrip().startswith(("{", "```")):
                        suppress_stream = True
                if on_sentence and not suppress_stream:
                    while True:
                        m = re.search(r"([.!?।])(?:\s+|$)|\n", buf)
                        if not m:
                            break
                        cut = m.end()
                        cand = buf[:cut].strip()
                        if len(cand) < 18 and len(buf) < 90 and not buf[cut:].strip():
                            break
                        buf = buf[cut:].lstrip()
                        if cand:
                            try:
                                on_sentence(cand)
                            except Exception:
                                pass

        if on_sentence and not suppress_stream and buf.strip():
            try:
                on_sentence(buf.strip())
            except Exception:
                pass
        return "".join(full_parts).strip(), model

    def generate_stream(
        self,
        prompt: str,
        system: str = "",
        tier: str = "fast",
        use_cache: bool = True,
        temperature: float = 0.4,
        max_tokens: int = 1200,
        task_type: Optional[str] = None,
        on_sentence=None,
    ) -> LLMResponse:
        """Stream LLM response sentence-by-sentence for <1s voice latency, with safe fallback to generate()."""
        if on_sentence is None:
            return self.generate(
                prompt, system=system, tier=tier, use_cache=use_cache,
                temperature=temperature, max_tokens=max_tokens, task_type=task_type,
            )
        resolved_task = task_type if task_type in TASK_TYPES else self.classify_request(prompt, tier=tier)
        cache_key = ""
        if self.cache and use_cache:
            cache_key = self.cache.make_key(prompt, system, tier)
            hit = self.cache.get(cache_key)
            if hit is not None:
                if not hit.lstrip().startswith(("{", "```")):
                    try:
                        on_sentence(hit)
                    except Exception:
                        pass
                return LLMResponse(
                    text=hit, provider="cache", model="sqlite-cache",
                    cached=True, latency_ms=0.5, task_type=resolved_task,
                )

        sse_providers = {"cerebras", "groq", "openrouter", "nvidia"}
        emitted_any = False

        def _tracking_on_sentence(s: str) -> None:
            nonlocal emitted_any
            emitted_any = True
            on_sentence(s)

        for provider in self.select_provider_order(resolved_task):
            if provider == "offline":
                break
            if self._is_cooling_down(provider) or not self._provider_key(provider):
                continue
            if provider not in sse_providers:
                break
            start = time.perf_counter()
            try:
                req_timeout = self._task_timeout(resolved_task, provider)
                text, model = self._stream_openai_compatible(
                    provider, prompt, system, tier, temperature, max_tokens, req_timeout, _tracking_on_sentence
                )
                latency = (time.perf_counter() - start) * 1000.0
                if self._validate_response(text):
                    cost = self._estimate_cost(provider, prompt + system, text)
                    if self.cache and use_cache and cache_key:
                        self.cache.set(cache_key, text, provider=provider)
                    self._record_usage(provider, model, prompt + system, text, cost)
                    self._record_telemetry(provider, ok=True, latency_ms=latency)
                    self.last_provider = provider
                    self.last_latency_ms = round(latency, 1)
                    return LLMResponse(
                        text=text, provider=provider, model=model,
                        cached=False, latency_ms=round(latency, 1),
                        estimated_cost_usd=cost, task_type=resolved_task,
                    )
            except Exception as exc:
                friendly = _format_http_error(exc)
                self._record_telemetry(provider, ok=False, error=friendly)
                if "429" in str(exc) or "rate" in str(exc).lower() or "quota" in str(exc).lower():
                    self._set_cooldown(provider, 60.0)
                else:
                    self._set_cooldown(provider, 20.0)
                if emitted_any:
                    break
                continue

        # Fallback cleanly to non-streaming generate() (e.g. Gemini, OpenAI, or offline)
        res = self.generate(
            prompt, system=system, tier=tier, use_cache=use_cache,
            temperature=temperature, max_tokens=max_tokens, task_type=resolved_task,
        )
        if not emitted_any and res.text and not res.text.lstrip().startswith(("{", "```")):
            try:
                on_sentence(res.text)
            except Exception:
                pass
        return res

    def _call_with_retry(
        self,
        provider: str,
        prompt: str,
        system: str,
        tier: str,
        temperature: float,
        max_tokens: int,
        timeout: int = 8,
    ) -> tuple[str, str]:
        """Make one bounded request; let the router fail over instead of retrying slowly."""
        if provider == "gemini":
            return self._call_gemini(prompt, system, tier, temperature, max_tokens, timeout=timeout)
        if provider in {"cerebras", "openrouter", "nvidia"}:
            return self._call_openai_compatible(provider, prompt, system, temperature, max_tokens, timeout=timeout)
        if provider == "groq":
            return self._call_groq(prompt, system, tier, temperature, max_tokens, timeout=timeout)
        if provider == "openai":
            return self._call_openai(prompt, system, tier, temperature, max_tokens, timeout=timeout)
        raise ValueError(f"Unknown provider: {provider}")

    def _call_gemini(self, prompt: str, system: str, tier: str, temperature: float, max_tokens: int, timeout: int = 8) -> tuple[str, str]:
        """Call Gemini over bounded-time REST so a stalled provider cannot block fallback."""
        model = self.config.gemini_pro_model if tier == "pro" else self.config.gemini_fast_model
        ver = self.config.gemini_api_version or "v1"
        url = f"https://generativelanguage.googleapis.com/{ver}/models/{model}:generateContent"
        payload: dict = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
        }
        if system:
            payload["systemInstruction"] = {"parts": [{"text": system}]}
        data = _http_json(
            url, payload, {"x-goog-api-key": self.config.gemini_api_key}, timeout=timeout
        )
        cands = data.get("candidates") or []
        if not cands:
            return "", model
        parts = (cands[0].get("content") or {}).get("parts") or []
        text = "".join(str(p.get("text", "")) for p in parts).strip()
        return text, model

    def _call_openai_compatible(
        self, provider: str, prompt: str, system: str,
        temperature: float, max_tokens: int, timeout: int = 8,
    ) -> tuple[str, str]:
        """Call Cerebras, OpenRouter or NVIDIA NIM through OpenAI-compatible APIs."""
        if provider == "cerebras":
            api_key = self.config.cerebras_api_key
            model = self.config.cerebras_model
            url = "https://api.cerebras.ai/v1/chat/completions"
            headers = {"Authorization": f"Bearer {api_key}"}
        elif provider == "openrouter":
            api_key = self.config.openrouter_api_key
            model = self.config.openrouter_model
            url = "https://openrouter.ai/api/v1/chat/completions"
            headers = {
                "Authorization": f"Bearer {api_key}",
                "HTTP-Referer": "https://github.com/rustmofficialwork-lab/Jarvis",
                "X-Title": "JARVIS Desktop",
            }
        elif provider == "nvidia":
            api_key = self.config.nvidia_api_key
            model = self.config.nvidia_model
            url = "https://integrate.api.nvidia.com/v1/chat/completions"
            headers = {"Authorization": f"Bearer {api_key}"}
        else:
            raise ValueError(f"Unsupported compatible provider: {provider}")
        messages = ([{"role": "system", "content": system}] if system else []) + [
            {"role": "user", "content": prompt}
        ]
        data = _http_json(
            url,
            {"model": model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens},
            headers,
            timeout=timeout,
        )
        choices = data.get("choices") or []
        if not choices:
            return "", model
        return str((choices[0].get("message") or {}).get("content", "")).strip(), model

    def _call_groq(self, prompt: str, system: str, tier: str, temperature: float, max_tokens: int, timeout: int = 8) -> tuple[str, str]:
        """Use bounded-time REST instead of SDK defaults that may wait too long."""
        model = self.config.groq_pro_model if tier == "pro" else self.config.groq_fast_model
        messages = ([{"role": "system", "content": system}] if system else []) + [
            {"role": "user", "content": prompt}
        ]
        data = _http_json(
            "https://api.groq.com/openai/v1/chat/completions",
            {"model": model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens},
            {"Authorization": f"Bearer {self.config.groq_api_key}"},
            timeout=timeout,
        )
        choices = data.get("choices") or []
        if not choices:
            return "", model
        return str((choices[0].get("message") or {}).get("content", "")).strip(), model

    def _call_openai(self, prompt: str, system: str, tier: str, temperature: float, max_tokens: int, timeout: int = 8) -> tuple[str, str]:
        """Call OpenAI using its SDK when available, with a REST fallback when it is not installed."""
        model = self.config.openai_pro_model if tier == "pro" else self.config.openai_fast_model
        try:
            from openai import OpenAI  # type: ignore
            client = OpenAI(api_key=self.config.openai_api_key, timeout=timeout, max_retries=0)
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
            data = _http_json(url, payload, {"Authorization": f"Bearer {self.config.openai_api_key}"}, timeout=timeout)
            return _extract_openai_response_text(data), model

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
        """Produce a deterministic local response when no model provider succeeds."""
        low = prompt.lower()
        if re.search(r"\b(?:hello|hi|hey|namaste|salam)\b", low):
            return "Hello! Main Offline Reflex mode mein online hoon — apps, files, timers, knowledge search, aur project builder bina API key ke bhi chal sakte hain."
        if re.search(r"\b(?:who are you|kaun ho|tum kaun)\b", low):
            return "Main JARVIS v5 hoon — self-healing, multi-agent voice assistant."
        return (
            "Abhi koi cloud LLM API key configured nahi hai ya internet offline hai. "
            "Basic system commands, file tools, timers, knowledge search, Time-Machine undo, aur starter Builder templates offline ready hain. "
            "Full AI power ke liye Settings mein Cerebras, Groq, Gemini, OpenRouter, ya NVIDIA API key add karein."
        )
