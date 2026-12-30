"""Model-free compatibility layer.

All local and cloud language-model execution has been removed. This module
keeps a small compatibility surface so existing voice, command, and automation
components can start without importing or contacting any model provider.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional, Any


@dataclass
class LLMResponse:
    text: str
    provider: str = "disabled"
    model: str = "none"
    cached: bool = False
    latency_ms: float = 0.0
    estimated_cost_usd: float = 0.0
    error: str = "Language-model support has been removed."
    task_type: str = "simple"


class LLMRouter:
    """Disabled adapter retained temporarily for callers not yet refactored."""

    def __init__(self, config: Any = None, cache: Any = None):
        self.config = config
        self.cache = None
        data_dir = getattr(config, "data_dir", Path("."))
        self.usage_path = Path(data_dir) / "usage_stats.json"
        self.usage: Dict[str, object] = {
            "total_calls": 0, "providers": {}, "estimated_cost_usd": 0.0
        }

    def reload_config(self, config: Any) -> None:
        self.config = config

    @staticmethod
    def classify_request(prompt: str, tier: str = "fast") -> str:
        return "local_offline"

    def select_provider_order(self, task_type: str = "simple") -> list[str]:
        return []

    def get_provider_status(self) -> Dict[str, Dict[str, object]]:
        return {}

    def health_check(self, provider: str, api_key: Optional[str] = None, timeout: int = 8) -> Dict[str, object]:
        return {
            "ok": False,
            "status": "disabled",
            "latency_ms": None,
            "detail": "Language-model support has been removed.",
            "model": "none",
        }

    def generate(
        self, prompt: str, system: str = "", tier: str = "fast",
        use_cache: bool = True, temperature: float = 0.4,
        max_tokens: int = 1200, task_type: Optional[str] = None,
    ) -> LLMResponse:
        return LLMResponse(
            text="AI model features are disabled. Voice commands and fixed automations remain available.",
            task_type=task_type or "local_offline",
        )

    def analyze_image(self, image_path: Path, prompt: str) -> LLMResponse:
        return LLMResponse(
            text="Image analysis is unavailable because model support has been removed.",
            task_type="local_offline",
        )
