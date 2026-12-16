import os, urllib.request

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MODELS_DIR = os.path.join(BASE_DIR, "models")

REQUIRED_MODELS = {
    os.path.join(MODELS_DIR, "qwen2.5-1.5b-instruct.gguf"): "https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf",
    os.path.join(BASE_DIR, "kokoro-v1.0.onnx"): "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx",
    os.path.join(BASE_DIR, "voices-v1.0.bin"): "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin",
}

def ensure_all_models():
    os.makedirs(MODELS_DIR, exist_ok=True)
    main_txt = ""
    for fn in ("main.py", "brain.py"):
        p = os.path.join(BASE_DIR, fn)
        if os.path.exists(p):
            main_txt += open(p, "r", encoding="utf-8", errors="ignore").read()
    for dest, url in REQUIRED_MODELS.items():
        fname = os.path.basename(dest)
        if fname != "qwen2.5-1.5b-instruct.gguf" and fname not in main_txt:
            continue
        alt = os.path.join(MODELS_DIR, fname)
        if (os.path.exists(dest) and os.path.getsize(dest) > 1024) or (os.path.exists(alt) and os.path.getsize(alt) > 1024):
            continue
        urllib.request.urlretrieve(url, dest)

if __name__ == "__main__":
    ensure_all_models()
