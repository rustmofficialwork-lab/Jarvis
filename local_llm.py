import json
import os
import requests
from llama_cpp import Llama

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MODEL_PATH = os.path.join(BASE_DIR, "models", "qwen2.5-1.5b-instruct.gguf")
_llm = None
_hooked = False
_orig_post = requests.post
_orig_get = requests.get

def model_exists() -> bool:
    return os.path.exists(MODEL_PATH) and os.path.getsize(MODEL_PATH) > 100 * 1024 * 1024

def get_llm():
    global _llm
    if _llm is None:
        if not model_exists():
            raise FileNotFoundError(f"Local GGUF model missing: {MODEL_PATH}")
        _llm = Llama(
            model_path=MODEL_PATH,
            n_ctx=2048,
            n_threads=max(2, (os.cpu_count() or 4) - 1),
            verbose=False,
        )
    return _llm

def warmup() -> bool:
    try:
        get_llm()
        return True
    except Exception:
        return False

def chat(model=None, messages=None, stream=False, options=None, **kwargs):
    opts = options or {}
    max_tokens = int(opts.get("num_predict", 512) or 512)
    temperature = float(opts.get("temperature", 0.3) or 0.3)
    llm = get_llm()
    res = llm.create_chat_completion(
        messages=messages or [],
        temperature=temperature,
        max_tokens=max_tokens,
    )
    reply = res["choices"][0]["message"]["content"]
    return {"message": {"role": "assistant", "content": reply}, "done": True}

def generate(model=None, prompt="", options=None, **kwargs):
    res = chat(messages=[{"role": "user", "content": prompt}], options=options)
    return {"response": res["message"]["content"], "done": True}

class _LocalOllamaResponse:
    def __init__(self, payload: dict, status_code: int = 200):
        self._payload = payload
        self.status_code = status_code
        self.text = json.dumps(payload, ensure_ascii=False)
        self.content = self.text.encode("utf-8")

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"Local LLM error: {self.status_code}")

    def json(self):
        return self._payload

    def iter_lines(self, decode_unicode=False):
        line = json.dumps(self._payload, ensure_ascii=False)
        yield line if decode_unicode else line.encode("utf-8")

def _is_local_ollama(url) -> bool:
    u = str(url or "")
    return "127.0.0.1:11434" in u or "localhost:11434" in u

def _patched_get(url, *args, **kwargs):
    if _is_local_ollama(url):
        if "/api/tags" in str(url):
            return _LocalOllamaResponse({"models": [{"name": "qwen2.5:1.5b"}]})
        return _LocalOllamaResponse({"status": "ok"})
    return _orig_get(url, *args, **kwargs)

def _patched_post(url, *args, **kwargs):
    if _is_local_ollama(url):
        body = kwargs.get("json") or {}
        u = str(url)
        if "/api/chat" in u:
            return _LocalOllamaResponse(chat(model=body.get("model"), messages=body.get("messages", []), options=body.get("options")))
        if "/api/generate" in u:
            return _LocalOllamaResponse(generate(model=body.get("model"), prompt=body.get("prompt", ""), options=body.get("options")))
        return _LocalOllamaResponse({"status": "ok"})
    return _orig_post(url, *args, **kwargs)

def install_hook():
    global _hooked
    if not _hooked:
        requests.get = _patched_get
        requests.post = _patched_post
        _hooked = True

install_hook()
