"""Safe setup verifier for JARVIS cloud API providers and voice readiness."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config import JarvisConfig
from core.llm_clients import LLMRouter, PRIMARY_CLOUD_PROVIDERS


def run_verification(probe_network: bool = False) -> dict:
    cfg = JarvisConfig.from_env(base_dir=ROOT, load_env=True)
    router = LLMRouter(cfg)
    status = router.get_provider_status()

    provider_report = {}
    for prov in PRIMARY_CLOUD_PROVIDERS:
        info = dict(status.get(prov, {}))
        entry = {
            "configured": bool(info.get("configured")),
            "model": info.get("model"),
            "status": info.get("status"),
        }
        if probe_network and entry["configured"]:
            hc = router.health_check(prov, timeout=5)
            entry["live_ok"] = bool(hc.get("ok"))
            entry["latency_ms"] = hc.get("latency_ms")
            entry["detail"] = str(hc.get("detail", ""))
        provider_report[prov] = entry

    from core.http_client import http_backend_name

    voice_info = {
        "groq_whisper_ready": bool(cfg.groq_api_key),
        "barge_in_enabled": cfg.voice_barge_in_enabled,
        "language_mode": cfg.voice_language_mode,
        "online_stt_allowed": cfg.voice_allow_online_stt,
    }
    return {
        "version": cfg.version,
        "http_backend": http_backend_name(),
        "hybrid_rag_ready": bool(cfg.gemini_api_key or cfg.openai_api_key),
        "configured_cloud_count": len([p for p in PRIMARY_CLOUD_PROVIDERS if provider_report[p]["configured"]]),
        "providers": provider_report,
        "voice": voice_info,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Verify JARVIS live setup without exposing secrets.")
    parser.add_argument("--probe", action="store_true", help="Probe configured cloud APIs.")
    args = parser.parse_args()
    print(json.dumps(run_verification(probe_network=args.probe), indent=2))
