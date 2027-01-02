"""Optional opt-in ultra-fast Cloud Hybrid STT (Groq Audio API, zero external dependencies).

Used ONLY when the user explicitly turns on 'Hybrid Fast STT (Groq)' in Dashboard and
has a Groq API key configured. Any network failure silently falls back to offline TinyASR.
"""
from __future__ import annotations

import io
import json
import logging
import urllib.request
import wave

log = logging.getLogger("jarvis.cloud_stt")

_GROQ_STT_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
_GROQ_STT_MODEL = "whisper-large-v3-turbo"


def transcribe_pcm_groq(
    pcm_bytes: bytes,
    *,
    api_key: str,
    sample_rate: int = 16000,
    language_mode: str = "hinglish",
    prompt: str = "JARVIS, Hey JARVIS, Boss",
    timeout: float = 6.0,
) -> str:
    """Transcribe 16-bit mono PCM audio via Groq's low-latency audio endpoint."""
    key = (api_key or "").strip()
    if not key or not pcm_bytes:
        return ""
    try:
        wav_buf = io.BytesIO()
        with wave.open(wav_buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(int(sample_rate or 16000))
            wf.writeframes(pcm_bytes)
        wav_bytes = wav_buf.getvalue()

        boundary = "----JarvisHybridSTTBoundary7e2a"
        body = bytearray()
        fields = [
            ("model", _GROQ_STT_MODEL),
            ("response_format", "json"),
            ("temperature", "0"),
            ("prompt", (prompt or "JARVIS, Hey JARVIS, Boss")[:200]),
        ]
        mode = (language_mode or "hinglish").strip().lower()
        if mode in {"en", "english"}:
            fields.append(("language", "en"))
        elif mode in {"hi", "hindi"}:
            fields.append(("language", "hi"))
        for name, val in fields:
            body.extend(f"--{boundary}\r\n".encode("ascii"))
            body.extend(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("ascii"))
            body.extend(f"{val}\r\n".encode("utf-8"))
        body.extend(f"--{boundary}\r\n".encode("ascii"))
        body.extend(b'Content-Disposition: form-data; name="file"; filename="speech.wav"\r\n')
        body.extend(b"Content-Type: audio/wav\r\n\r\n")
        body.extend(wav_bytes)
        body.extend(f"\r\n--{boundary}--\r\n".encode("ascii"))

        req = urllib.request.Request(
            _GROQ_STT_URL,
            data=bytes(body),
            method="POST",
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "User-Agent": "JARVIS/5.9",
            },
        )
        with urllib.request.urlopen(req, timeout=float(timeout)) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        return str(data.get("text") or "").strip()
    except Exception as exc:
        log.debug("Cloud hybrid STT fallback to TinyASR: %s", exc)
        return ""
