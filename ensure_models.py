import os
import urllib.request

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MODELS_DIR = os.path.join(BASE_DIR, "models")

REQUIRED_MODELS = {
    "qwen2.5-0.5b-instruct.gguf": (
        "https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/main/"
        "qwen2.5-0.5b-instruct-q4_k_m.gguf",
        400 * 1024 * 1024,
    ),
    "kokoro-v1.0.onnx": (
        "https://github.com/thewh1teagle/kokoro-onnx/releases/download/"
        "model-files-v1.0/kokoro-v1.0.onnx",
        1024 * 1024,
    ),
    "voices-v1.0.bin": (
        "https://github.com/thewh1teagle/kokoro-onnx/releases/download/"
        "model-files-v1.0/voices-v1.0.bin",
        1024 * 1024,
    ),
}


def _valid_file(path, minimum_size):
    return os.path.isfile(path) and os.path.getsize(path) >= minimum_size


def _download(url, destination, minimum_size):
    os.makedirs(os.path.dirname(destination), exist_ok=True)
    temporary = destination + ".part"
    try:
        if os.path.exists(temporary):
            os.remove(temporary)
        request = urllib.request.Request(
            url,
            headers={"User-Agent": "JARVIS-Desktop-Model-Setup"},
        )
        with urllib.request.urlopen(request, timeout=60) as response, open(temporary, "wb") as output:
            while True:
                block = response.read(1024 * 1024)
                if not block:
                    break
                output.write(block)
        if not _valid_file(temporary, minimum_size):
            raise RuntimeError(f"Downloaded file is incomplete: {os.path.basename(destination)}")
        os.replace(temporary, destination)
    finally:
        if os.path.exists(temporary):
            try:
                os.remove(temporary)
            except OSError:
                pass


def _remove_legacy_qwen_model():
    """Remove only the previous JARVIS-managed 1.5B model after the new model is ready."""
    legacy_names = (
        "qwen2.5-1.5b-instruct.gguf",
        "qwen2.5-1.5b-instruct-q4_k_m.gguf",
    )
    for folder in (MODELS_DIR, BASE_DIR):
        for filename in legacy_names:
            path = os.path.join(folder, filename)
            try:
                if os.path.isfile(path):
                    os.remove(path)
            except OSError:
                # A locked legacy file must not prevent JARVIS from starting.
                pass


def ensure_all_models():
    os.makedirs(MODELS_DIR, exist_ok=True)
    language_model = "qwen2.5-0.5b-instruct.gguf"
    language_model_ready = False

    for filename, (url, minimum_size) in REQUIRED_MODELS.items():
        destination = os.path.join(MODELS_DIR, filename)
        legacy_destination = os.path.join(BASE_DIR, filename)
        if _valid_file(destination, minimum_size) or _valid_file(legacy_destination, minimum_size):
            if filename == language_model:
                language_model_ready = True
        else:
            print(f"Downloading {filename} ...", flush=True)
            _download(url, destination, minimum_size)
            print(f"Ready: {filename}", flush=True)
            if filename == language_model:
                language_model_ready = _valid_file(destination, minimum_size)

        # Remove the previous model as soon as its replacement is verified,
        # without waiting for unrelated speech assets to finish downloading.
        if filename == language_model and language_model_ready:
            _remove_legacy_qwen_model()

    # Pre-download speech assets so first app launch does not trigger a second download.
    try:
        from faster_whisper import WhisperModel
        from faster_whisper.utils import download_model
        whisper_path = os.path.join(MODELS_DIR, "whisper-tiny")
        whisper_weights = os.path.join(whisper_path, "model.bin")
        print("Preparing Whisper tiny speech model ...", flush=True)
        if not os.path.isfile(whisper_weights):
            download_model("tiny", output_dir=whisper_path)
        if not _valid_file(whisper_weights, 50 * 1024 * 1024):
            raise RuntimeError("Whisper tiny model download is incomplete.")
        WhisperModel(whisper_path, device="cpu", compute_type="int8")
        print("Ready: Whisper tiny", flush=True)
    except Exception as exc:
        raise RuntimeError(f"Whisper model setup failed: {exc}") from exc

    try:
        # Recent openWakeWord wheels intentionally omit pretrained ONNX assets.
        # Download only the requested wake word plus its shared ONNX feature models.
        from openwakeword.utils import download_models
        from openwakeword.model import Model as OwwModel
        print("Preparing hey_jarvis wake-word model ...", flush=True)
        download_models(["hey_jarvis"])
        OwwModel(wakeword_models=["hey_jarvis"], inference_framework="onnx")
        print("Ready: hey_jarvis wake-word model", flush=True)
    except Exception as exc:
        raise RuntimeError(f"Wake-word model setup failed: {exc}") from exc

    return True


if __name__ == "__main__":
    try:
        ensure_all_models()
        print("All required JARVIS models are ready.")
    except Exception as exc:
        print(f"MODEL SETUP FAILED: {exc}")
        raise
