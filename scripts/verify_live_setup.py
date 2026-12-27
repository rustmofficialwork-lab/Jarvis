"""Safe setup verifier for JARVIS cloud providers, Ollama qwen2.5:1.5b, and voice readiness."""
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
    for prov in (*PRIMARY_CLOUD_PROVIDERS, "ollama"):
        info = dict(status.get(prov, {}))
        entry = {
            "configured": bool(info.get("configured")),
            "model": info.get("model"),
            "status": info.get("status"),
        }
        if probe_network and (prov == "ollama" or entry["configured"]):
            hc = router.health_check(prov, timeout=5)
            entry["live_ok"] = bool(hc.get("ok"))
            entry["latency_ms"] = hc.get("latency_ms")
            entry["detail"] = str(hc.get("detail", ""))
        provider_report[prov] = entry

    voice_files = {
        "vosk_hi_exists": (ROOT / cfg.voice_vosk_hi_path).exists(),
        "vosk_en_exists": (ROOT / cfg.voice_vosk_en_path).exists(),
        "barge_in_enabled": cfg.voice_barge_in_enabled,
        "language_mode": cfg.voice_language_mode,
        "online_stt_allowed": cfg.voice_allow_online_stt,
    }
    return {
        "version": cfg.version,
        "local_model_pinned": cfg.ollama_model,
        "configured_cloud_count": len([p for p in PRIMARY_CLOUD_PROVIDERS if provider_report[p]["configured"]]),
        "providers": provider_report,
        "voice": voice_files,
        "mcp_config_present": cfg.mcp_config_path.exists(),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Verify JARVIS live setup without exposing secrets.")
    parser.add_argument("--probe", action="store_true", help="Probe configured cloud APIs and local Ollama.")
    args = parser.parse_args()
    print(json.dumps(run_verification(probe_network=args.probe), indent=2))
