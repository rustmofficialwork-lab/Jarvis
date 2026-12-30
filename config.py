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
        """No cloud model providers are configured in this model-free build."""
        return []

    def safe_summary(self) -> Dict[str, object]:
        """Return config summary without exposing any secrets."""
        return {
            "version": self.version,
            "voice_enabled": self.voice_enabled,
            "hud_enabled": self.hud_enabled,
            "auto_heal": self.auto_heal,
            "auto_skill_synthesis": self.auto_skill_synthesis,
            "dashboard_url": f"http://{self.dashboard_host}:{self.dashboard_port}",
            "device_bridge_enabled": self.device_bridge_enabled,
            "auto_update": self.auto_update,
            "browser_auto_install": self.browser_auto_install,
            "auto_backup": self.auto_backup,
        }
