"""Centralized configuration loader for JARVIS v5.1.

Works with pure Python stdlib (no python-dotenv required) and safely creates
all runtime folders and defaults on first run.
"""
from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List

BASE_DIR = Path(os.environ.get(
    "JARVIS_HOME",
    str(Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent),
)).resolve()

IMMUTABLE_FILES: List[str] = [
    "core/safety.py",
    "core/supervisor.py",
]


def _parse_bool(val: str | None, default: bool = False) -> bool:
    """Parse a common environment boolean value, using default when unset."""
    if val is None or val == "":
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


def _parse_int(val: str | None, default: int) -> int:
    """Parse an integer environment value with a safe default."""
    if val is None or val.strip() == "":
        return default
    try:
        return int(val.strip())
    except ValueError:
        return default


def _parse_float(val: str | None, default: float) -> float:
    """Parse a floating-point environment value with a safe default."""
    if val is None or not val.strip():
        return default
    try:
        return float(val.strip())
    except ValueError:
        return default


def load_dotenv_file(env_path: Path | None = None, override: bool = False) -> Dict[str, str]:
    """Load simple KEY=VALUE pairs from .env without requiring python-dotenv."""
    path = env_path or (BASE_DIR / ".env")
    loaded: Dict[str, str] = {}
    if not path.exists():
        return loaded
    try:
        for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()
            if (value.startswith('"') and value.endswith('"')) or (
                value.startswith("'") and value.endswith("'")
            ):
                if len(value) >= 2:
                    value = value[1:-1]
            if not key:
                continue
            loaded[key] = value
            if override or key not in os.environ:
                os.environ[key] = value
    except OSError:
        pass
    return loaded



_FEMALE_VOICE_TOKENS = ("neerja", "swara", "zira", "heera", "aria", "jenny", "sonia", "natasha", "female")


def ensure_male_tts_voice(voice_name: str, default: str = "en-IN-PrabhatNeural") -> str:
    """Enforce male TTS voice even if an older .env saved a female voice name."""
    raw = (voice_name or "").strip()
    if not raw or any(tok in raw.lower() for tok in _FEMALE_VOICE_TOKENS):
        return default
    return raw


def save_env_key(key: str, value: str, env_path: Path | None = None) -> Path:
    """Safely update or append a single KEY=VALUE entry inside .env."""
    path = env_path or (BASE_DIR / ".env")
    lines: List[str] = []
    found = False
    clean_val = value.replace("\n", "").replace("\r", "").strip()
    if path.exists():
        for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            stripped = raw.strip()
            if stripped and not stripped.startswith("#") and "=" in stripped:
                k = stripped.split("=", 1)[0].strip()
                if k == key:
                    lines.append(f"{key}={clean_val}")
                    found = True
                    continue
            lines.append(raw)
    if not found:
        lines.append(f"{key}={clean_val}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.environ[key] = clean_val
    return path


def ensure_directories(base_dir: Path = BASE_DIR) -> None:
    """Ensure every runtime directory exists."""
    for name in (
        "core",
        "skills",
        "skills/drafts",
        "data",
        "data/inbox",
        "knowledge",
        "models",
        "voice_cues",
        "workspace",
        "sandbox",
        "snapshots",
        "logs",
    ):
        (base_dir / name).mkdir(parents=True, exist_ok=True)


def load_version_info(base_dir: Path = BASE_DIR) -> Dict[str, str]:
    """Load version metadata, falling back to the built-in version values."""
    version_file = base_dir / "version.json"
    default = {"name": "JARVIS", "version": "5.9.1", "channel": "stable"}
    if not version_file.exists():
        return default
    try:
        data = json.loads(version_file.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {**default, **{str(k): str(v) for k, v in data.items()}}
    except (OSError, json.JSONDecodeError):
        pass
    return default


@dataclass
class JarvisConfig:
    """Central typed configuration and runtime paths for one JARVIS installation."""
    base_dir: Path = BASE_DIR
    data_dir: Path = field(default_factory=lambda: BASE_DIR / "data")
    logs_dir: Path = field(default_factory=lambda: BASE_DIR / "logs")
    knowledge_dir: Path = field(default_factory=lambda: BASE_DIR / "knowledge")
    workspace_dir: Path = field(default_factory=lambda: BASE_DIR / "workspace")
    sandbox_dir: Path = field(default_factory=lambda: BASE_DIR / "sandbox")
    snapshots_dir: Path = field(default_factory=lambda: BASE_DIR / "snapshots")
    skills_dir: Path = field(default_factory=lambda: BASE_DIR / "skills")
    drafts_dir: Path = field(default_factory=lambda: BASE_DIR / "skills" / "drafts")
    mcp_enabled: bool = False
    mcp_config_path: Path = field(default_factory=lambda: BASE_DIR / "data" / "mcp_servers.json")

    # Providers
    provider_order: List[str] = field(
        default_factory=lambda: ["cerebras", "groq", "gemini", "openrouter", "nvidia", "ollama", "offline"]
    )
    gemini_api_key: str = ""
    gemini_fast_model: str = "gemini-4-hydrogen"
    gemini_pro_model: str = "gemini-4-carbon"
    gemini_api_version: str = "v1"

    cerebras_api_key: str = ""
    cerebras_model: str = "qwen-3.8-27b"

    openrouter_api_key: str = ""
    openrouter_model: str = "openai/gpt-oss-20b"

    nvidia_api_key: str = ""
    nvidia_model: str = "meta/llama-3.3-70b-instruct"

    groq_api_key: str = ""
    groq_fast_model: str = "llama-3.1-8b-instant"
    groq_pro_model: str = "openai/gpt-oss-120b"

    openai_api_key: str = ""
    openai_fast_model: str = "gpt-6.1-terra"
    openai_pro_model: str = "gpt-6.2-sol"

    ollama_base_url: str = "http://127.0.0.1:11434/v1"
    ollama_model: str = "qwen2.5:1.5b"

    # Voice & HUD
    voice_enabled: bool = False
    hud_enabled: bool = True
    wake_word: str = "jarvis"
    tts_voice: str = "en-IN-PrabhatNeural"
    stt_engine: str = "auto"
    voice_auto_start: bool = False
    voice_wake_word: str = "hey jarvis"
    voice_language_mode: str = "hinglish"
    voice_stt_provider: str = "auto"
    voice_allow_online_stt: bool = True
    voice_online_locale: str = "en-IN"
    voice_whisper_model: str = "small"
    voice_vosk_hi_path: str = "models/vosk-model-small-hi-0.22"
    voice_vosk_en_path: str = "models/vosk-model-small-en-in-0.4"
    voice_barge_in_enabled: bool = True
    voice_dedup_window_sec: float = 4.0
    voice_follow_up_sec: float = 10.0
    biometrics_enabled: bool = False
    sensitive_pin: str = ""

    # Personality
    tone_mode: str = "auto"
    user_title: str = "Boss"

    # Self-healing & Evolution
    auto_heal: bool = True
    auto_skill_synthesis: bool = True
    max_heal_attempts: int = 2
    proactive_enabled: bool = True
    proactive_interval_sec: int = 120

    # Dashboard & Multi-Device Bridge
    dashboard_host: str = "127.0.0.1"
    dashboard_port: int = 8765
    device_bridge_enabled: bool = False
    device_bridge_host: str = "127.0.0.1"
    device_bridge_port: int = 8766
    device_bridge_token: str = ""

    # Auto-update
    auto_update: bool = False
    github_repo: str = ""

    # Version
    browser_auto_install: bool = False
    auto_backup: bool = True
    version: str = "5.9.1"

    @classmethod
    def from_env(cls, base_dir: Path | None = None, load_env: bool = True) -> "JarvisConfig":
        """Build configuration from environment values and prepare runtime directories."""
        root = Path(base_dir).resolve() if base_dir else BASE_DIR
        ensure_directories(root)
        if load_env:
            load_dotenv_file(root / ".env")
        ver = load_version_info(root)
        raw_order = os.environ.get("PROVIDER_ORDER", "cerebras,groq,gemini,openrouter,nvidia,ollama,offline")
        order = [p.strip().lower() for p in raw_order.split(",") if p.strip()]
        if "offline" not in order:
            order.append("offline")

        gemini_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or ""
        groq_fast_model = os.environ.get("GROQ_FAST_MODEL", "llama-3.1-8b-instant").strip()
        # Migrate the old invalid default so existing .env files do not keep breaking Groq.
        if groq_fast_model == "openai/gpt-oss-20b":
            groq_fast_model = "llama-3.1-8b-instant"
        return cls(
            base_dir=root,
            data_dir=root / "data",
            logs_dir=root / "logs",
            knowledge_dir=root / "knowledge",
            workspace_dir=root / "workspace",
            sandbox_dir=root / "sandbox",
            snapshots_dir=root / "snapshots",
            skills_dir=root / "skills",
            drafts_dir=root / "skills" / "drafts",
            mcp_enabled=_parse_bool(os.environ.get("MCP_ENABLED"), False),
            mcp_config_path=Path(os.environ.get("MCP_CONFIG_PATH", str(root / "data" / "mcp_servers.json"))),
            provider_order=order,
            gemini_api_key=gemini_key.strip(),
            gemini_fast_model=os.environ.get("GEMINI_FAST_MODEL", "gemini-4-hydrogen").strip(),
            gemini_pro_model=os.environ.get("GEMINI_PRO_MODEL", "gemini-4-carbon").strip(),
            gemini_api_version=os.environ.get("GOOGLE_GENAI_API_VERSION", "v1").strip(),
            cerebras_api_key=os.environ.get("CEREBRAS_API_KEY", "").strip(),
            cerebras_model=os.environ.get("CEREBRAS_MODEL", "qwen-3.8-27b").strip(),
            openrouter_api_key=os.environ.get("OPENROUTER_API_KEY", "").strip(),
            openrouter_model=os.environ.get("OPENROUTER_MODEL", "openai/gpt-oss-20b").strip(),
            nvidia_api_key=os.environ.get("NVIDIA_API_KEY", "").strip(),
            nvidia_model=os.environ.get("NVIDIA_MODEL", "meta/llama-3.3-70b-instruct").strip(),
            groq_api_key=os.environ.get("GROQ_API_KEY", "").strip(),
            groq_fast_model=groq_fast_model,
            groq_pro_model=os.environ.get("GROQ_PRO_MODEL", "openai/gpt-oss-120b").strip(),
            openai_api_key=os.environ.get("OPENAI_API_KEY", "").strip(),
            openai_fast_model=os.environ.get("OPENAI_FAST_MODEL", "gpt-6.1-terra").strip(),
            openai_pro_model=os.environ.get("OPENAI_PRO_MODEL", "gpt-6.2-sol").strip(),
            ollama_base_url=os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1").strip(),
            ollama_model="qwen2.5:1.5b",  # Fixed local model; ignore legacy OLLAMA_MODEL overrides.
            voice_enabled=_parse_bool(os.environ.get("JARVIS_VOICE_ENABLED"), False),
            hud_enabled=_parse_bool(os.environ.get("JARVIS_HUD_ENABLED"), True),
            wake_word=os.environ.get("JARVIS_WAKE_WORD", "jarvis").strip().lower(),
            tts_voice=ensure_male_tts_voice(os.environ.get("JARVIS_TTS_VOICE", "en-IN-PrabhatNeural")),
            stt_engine=os.environ.get("JARVIS_STT_ENGINE", "auto").strip().lower(),
            voice_auto_start=_parse_bool(os.environ.get("VOICE_AUTO_START"), False),
            voice_wake_word=os.environ.get("VOICE_WAKE_WORD", "hey jarvis").strip(),
            voice_language_mode=os.environ.get("VOICE_LANGUAGE_MODE", "hinglish").strip().lower(),
            voice_stt_provider=os.environ.get("VOICE_STT_PROVIDER", "auto").strip().lower(),
            voice_allow_online_stt=_parse_bool(os.environ.get("VOICE_ALLOW_ONLINE_STT"), True),
            voice_online_locale=os.environ.get("VOICE_ONLINE_LOCALE", "en-IN").strip(),
            voice_whisper_model=os.environ.get("VOICE_WHISPER_MODEL", "small").strip(),
            voice_vosk_hi_path=os.environ.get("VOICE_VOSK_HI_PATH", "models/vosk-model-small-hi-0.22").strip(),
            voice_vosk_en_path=os.environ.get("VOICE_VOSK_EN_PATH", "models/vosk-model-small-en-in-0.4").strip(),
            voice_barge_in_enabled=_parse_bool(os.environ.get("VOICE_BARGE_IN_ENABLED"), True),
            voice_dedup_window_sec=max(0.5, _parse_float(os.environ.get("VOICE_DEDUP_WINDOW_SEC"), 4.0)),
            voice_follow_up_sec=max(0.0, _parse_float(os.environ.get("VOICE_FOLLOW_UP_SEC"), 10.0)),
            biometrics_enabled=_parse_bool(os.environ.get("JARVIS_BIOMETRICS_ENABLED"), False),
            sensitive_pin=os.environ.get("JARVIS_SENSITIVE_PIN", "").strip(),
            tone_mode=os.environ.get("JARVIS_TONE_MODE", "auto").strip().lower(),
            user_title=os.environ.get("JARVIS_USER_TITLE", "Boss").strip() or "Boss",
            auto_heal=_parse_bool(os.environ.get("JARVIS_AUTO_HEAL"), True),
            auto_skill_synthesis=_parse_bool(os.environ.get("JARVIS_AUTO_SKILL_SYNTHESIS"), True),
            max_heal_attempts=max(1, _parse_int(os.environ.get("JARVIS_MAX_HEAL_ATTEMPTS"), 2)),
            proactive_enabled=_parse_bool(os.environ.get("JARVIS_PROACTIVE_ENABLED"), True),
            proactive_interval_sec=max(15, _parse_int(os.environ.get("JARVIS_PROACTIVE_INTERVAL_SEC"), 120)),
            dashboard_host=os.environ.get("JARVIS_DASHBOARD_HOST", "127.0.0.1").strip(),
            dashboard_port=_parse_int(os.environ.get("JARVIS_DASHBOARD_PORT"), 8765),
            device_bridge_enabled=_parse_bool(os.environ.get("JARVIS_DEVICE_BRIDGE_ENABLED"), False),
            device_bridge_host=os.environ.get("JARVIS_DEVICE_BRIDGE_HOST", "127.0.0.1").strip(),
            device_bridge_port=_parse_int(os.environ.get("JARVIS_DEVICE_BRIDGE_PORT"), 8766),
            device_bridge_token=os.environ.get("JARVIS_DEVICE_BRIDGE_TOKEN", "").strip(),
            auto_update=_parse_bool(os.environ.get("JARVIS_AUTO_UPDATE"), False),
            github_repo=os.environ.get("JARVIS_GITHUB_REPO", "").strip(),
            browser_auto_install=_parse_bool(os.environ.get("JARVIS_BROWSER_AUTO_INSTALL"), False),
            auto_backup=_parse_bool(os.environ.get("JARVIS_AUTO_BACKUP"), True),
            version=ver.get("version", "5.9.1"),
        )

    def configured_cloud_providers(self) -> List[str]:
        """Return cloud providers that have the required credentials configured."""
        active: List[str] = []
        if self.gemini_api_key:
            active.append("gemini")
        if self.cerebras_api_key:
            active.append("cerebras")
        if self.openrouter_api_key:
            active.append("openrouter")
        if self.nvidia_api_key:
            active.append("nvidia")
        if self.groq_api_key:
            active.append("groq")
        if self.openai_api_key:
            active.append("openai")
        return active

    def safe_summary(self) -> Dict[str, object]:
        """Return config summary without exposing any secrets."""
        return {
            "version": self.version,
            "provider_order": self.provider_order,
            "cloud_keys_configured": self.configured_cloud_providers(),
            "models": {
                "cerebras": self.cerebras_model,
                "gemini": self.gemini_fast_model,
                "openrouter": self.openrouter_model,
                "nvidia": self.nvidia_model,
                "groq": self.groq_fast_model,
                "openai": self.openai_fast_model,
                "ollama": self.ollama_model,
            },
            "voice_enabled": self.voice_enabled,
            "hud_enabled": self.hud_enabled,
            "auto_heal": self.auto_heal,
            "auto_skill_synthesis": self.auto_skill_synthesis,
            "dashboard_url": f"http://{self.dashboard_host}:{self.dashboard_port}",
            "device_bridge_enabled": self.device_bridge_enabled,
            "auto_update": self.auto_update,
            "browser_auto_install": self.browser_auto_install,
            "auto_backup": self.auto_backup,
            "local_model_pinned": "qwen2.5:1.5b",
        }
