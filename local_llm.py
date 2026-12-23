import json
import os
import threading
import requests
from llama_cpp import Llama

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MODEL_TAG = "qwen2.5:0.5b"
MODEL_MIN_BYTES = 400 * 1024 * 1024
MODEL_FILENAME = "qwen2.5-0.5b-instruct.gguf"
MODEL_PATHS = (
    os.path.join(BASE_DIR, "models", MODEL_FILENAME),
    os.path.join(BASE_DIR, MODEL_FILENAME),
)
_llm = None
_llm_lock = threading.RLock()
_orig_post = requests.post
_orig_get = requests.get


def resolve_model_path() -> str | None:
    for path in MODEL_PATHS:
        try:
            if os.path.isfile(path) and os.path.getsize(path) >= MODEL_MIN_BYTES:
                return path
        except OSError:
            continue
    return None


def model_exists() -> bool:
    return resolve_model_path() is not None


def get_llm():
    global _llm
    with _llm_lock:
        if _llm is None:
            model_path = resolve_model_path()
            if not model_path:
                expected = " or ".join(MODEL_PATHS)
                raise FileNotFoundError(
                    f"Local GGUF model missing or incomplete: {expected}. "
                    "Run ensure_models.py first."
                )
            _llm = Llama(
                model_path=model_path,
                n_ctx=2048,
                n_threads=max(2, min(8, (os.cpu_count() or 4) - 1)),
                verbose=False,
            )
        return _llm


def warmup() -> bool:
    """Load the local model and run a tiny inference; never hide startup failures."""
    try:
        llm = get_llm()
        with _llm_lock:
            result = llm.create_chat_completion(
                messages=[{"role": "user", "content": "Reply with OK."}],
                max_tokens=4,
                temperature=0.0,
            )
        content = ((result.get("choices") or [{}])[0].get("message") or {}).get("content", "")
        if not isinstance(content, str) or not content.strip():
            raise RuntimeError("Local Qwen warmup returned an empty response.")
        return True
    except Exception as exc:
        try:
            with open(os.path.join(BASE_DIR, "jarvis.log"), "a", encoding="utf-8") as handle:
                handle.write(
                    f"[LOCAL LLM] Startup warmup failed: {type(exc).__name__}: {exc}\\n"
                )
        except OSError:
            pass
        return False


def _option_or_default(options, key, default):
    """Use defaults only for missing/None options; preserve valid zero values."""
    value = options.get(key, default)
    return default if value is None else value


def _ollama_stream(llm, messages, options):
    max_tokens = int(_option_or_default(options, "num_predict", 140))
    temperature = float(_option_or_default(options, "temperature", 0.3))
    repeat_penalty = float(_option_or_default(options, "repeat_penalty", 1.1))
    with _llm_lock:
        stream = llm.create_chat_completion(
            messages=messages or [],
            temperature=temperature,
            max_tokens=max_tokens,
            repeat_penalty=repeat_penalty,
            stream=True,
        )
        try:
            for part in stream:
                choice = (part.get("choices") or [{}])[0]
                delta = choice.get("delta") or {}
                token = delta.get("content", "")
                if token:
                    chunk = {
                        "message": {"role": "assistant", "content": token},
                        "done": False,
                    }
                    yield (json.dumps(chunk, ensure_ascii=False) + "\n").encode("utf-8")
            yield b'{"message":{"role":"assistant","content":""},"done":true}\n'
        finally:
            close_stream = getattr(stream, "close", None)
            if callable(close_stream):
                close_stream()


def chat(model=None, messages=None, stream=False, options=None, response_format=None, **kwargs):
    opts = options or {}
    llm = get_llm()
    if stream:
        return _ollama_stream(llm, messages or [], opts)

    # llama.cpp model instances are not safe for overlapping completion calls.
    # Streaming requests use the same lock for the full generator lifetime.
    completion_args = {
        "messages": messages or [],
        "temperature": float(_option_or_default(opts, "temperature", 0.3)),
        "max_tokens": int(_option_or_default(opts, "num_predict", 512)),
        "repeat_penalty": float(_option_or_default(opts, "repeat_penalty", 1.1)),
    }
    if response_format is not None:
        completion_args["response_format"] = response_format
    with _llm_lock:
        result = llm.create_chat_completion(**completion_args)
    reply = result["choices"][0]["message"]["content"]
    return {"message": {"role": "assistant", "content": reply}, "done": True}


def generate(model=None, prompt="", options=None, **kwargs):
    result = chat(messages=[{"role": "user", "content": prompt}], options=options)
    return {"response": result["message"]["content"], "done": True}


class _LocalOllamaResponse:
    def __init__(self, payload, status_code=200, streaming=False):
        self._payload = payload
        self.status_code = status_code
        self.streaming = streaming
        self.headers = {"content-type": "application/x-ndjson" if streaming else "application/json"}
        self.url = "http://127.0.0.1:11434"
        self.reason = "OK"
        self._closed = False
        self.text = "" if streaming else json.dumps(payload, ensure_ascii=False)
        self.content = self.text.encode("utf-8")

    @property
    def ok(self):
        return self.status_code < 400

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"Local LLM error: {self.status_code}")

    def json(self):
        if self.streaming:
            raise ValueError("A streaming local response has no single JSON document.")
        return self._payload

    def iter_lines(self, decode_unicode=False):
        if self.streaming:
            for line in self._payload:
                if self._closed:
                    break
                yield line.decode("utf-8") if decode_unicode and isinstance(line, bytes) else line
        else:
            line = json.dumps(self._payload, ensure_ascii=False)
            yield line if decode_unicode else line.encode("utf-8")

    def close(self):
        self._closed = True
        close = getattr(self._payload, "close", None)
        if callable(close):
            close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False


def _is_local_ollama(url) -> bool:
    """Match only the actual local Ollama origin, never URL text or query parameters."""
    from urllib.parse import urlsplit
    try:
        parsed = urlsplit(str(url or "").strip())
        return (
            parsed.scheme.lower() == "http"
            and parsed.hostname in {"127.0.0.1", "localhost"}
            and parsed.port == 11434
        )
    except (TypeError, ValueError):
        return False


def request_get(url, *args, **kwargs):
    if _is_local_ollama(url):
        if "/api/tags" in str(url):
            return _LocalOllamaResponse({"models": [{"name": MODEL_TAG}]})
        return _LocalOllamaResponse({"status": "ok"})
    return _orig_get(url, *args, **kwargs)


def request_post(url, *args, **kwargs):
    if _is_local_ollama(url):
        body = kwargs.get("json") or {}
        endpoint = str(url)
        if "/api/chat" in endpoint:
            wants_stream = bool(body.get("stream", False))
            payload = chat(
                model=body.get("model"),
                messages=body.get("messages", []),
                stream=wants_stream,
                options=body.get("options"),
            )
            return _LocalOllamaResponse(payload, streaming=wants_stream)
        if "/api/generate" in endpoint:
            payload = generate(
                model=body.get("model"),
                prompt=body.get("prompt", ""),
                options=body.get("options"),
            )
            return _LocalOllamaResponse(payload)
        return _LocalOllamaResponse({"status": "ok"})
    return _orig_post(url, *args, **kwargs)
