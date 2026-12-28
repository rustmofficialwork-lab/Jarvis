"""JARVIS desktop application composition and lifecycle.

This module wires configuration, core services, the Brain runtime, optional
voice/UI integrations, and the interactive or one-shot command entry points.
Keep feature implementation in its owning core module; this file coordinates
startup, dependency injection, and orderly shutdown.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Dict, Optional

BASE_DIR = Path(os.environ.get(
    "JARVIS_HOME",
    str(Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent),
)).resolve()
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from bootstrap import ensure_default_files  # noqa: E402
from config import JarvisConfig, save_env_key  # noqa: E402
from core.agents import MultiAgentSwarm  # noqa: E402
from core.background_worker import BackgroundWorker  # noqa: E402
from core.benchmark import SelfBenchmark  # noqa: E402
from core.brain import Brain, BrainRuntime  # noqa: E402
from core.builder import AutonomousBuilder  # noqa: E402
from core.cache import PromptCache  # noqa: E402
from core.dashboard import StatusDashboard  # noqa: E402
from core.device_bridge import DeviceBridgeServer  # noqa: E402
from core.hud import FloatingHUD  # noqa: E402
from core.backup import BackupManager  # noqa: E402
from core.logging_system import configure_structured_logging, write_crash_report  # noqa: E402
from core.platform_info import collect_platform_report  # noqa: E402
from core.llm_clients import LLMRouter  # noqa: E402
from core.mcp_bridge import MCPBridge  # noqa: E402
from core.memory import MemoryEngine  # noqa: E402
from core.proactive import ProactiveMonitor, collect_system_metrics  # noqa: E402
from core.rag import LocalRAG  # noqa: E402
from core.reflex import ReflexEngine  # noqa: E402
from core.safety import classify_command  # noqa: E402
from core.self_healing import SelfHealingEngine  # noqa: E402
from core.supervisor import MCPToolSupervisor  # noqa: E402
from core.skills_loader import SkillsLoader  # noqa: E402
from core.time_machine import TimeMachine  # noqa: E402
from core.voice import RealtimeVoiceController, VoiceConfig, VoiceEngine  # noqa: E402
from updater import check_for_update  # noqa: E402


def _safe_print(msg: str) -> None:
    if sys.stdout is None:
        return
    try:
        print(msg, flush=True)
    except (OSError, AttributeError, ValueError):
        pass


def _has_interactive_stdin() -> bool:
    if sys.stdin is None:
        return False
    try:
        return not sys.stdin.closed
    except (AttributeError, ValueError):
        return False


class JarvisApp:
    """Own the application services and coordinate their lifecycle."""
    def __init__(self, base_dir: Optional[Path] = None, headless: bool = False):
        """Build the service graph for one JARVIS runtime rooted at base_dir."""
        root = Path(base_dir).resolve() if base_dir else BASE_DIR
        ensure_default_files(root)
        self.config = JarvisConfig.from_env(root)
        self.headless = headless
        self.log_path = configure_structured_logging(self.config.logs_dir)
        self.backup_mgr = BackupManager(self.config.base_dir)

        self.time_machine = TimeMachine(self.config.snapshots_dir)
        self.cache = PromptCache(self.config.data_dir / "cache.db")
        self.memory = MemoryEngine(
            db_path=self.config.data_dir / "memory.db",
            learned_reflexes_path=self.config.data_dir / "learned_reflexes.json",
        )
        self.rag = LocalRAG(self.config.knowledge_dir)
        self.rag.index()
        self.benchmark = SelfBenchmark(self.config.data_dir / "benchmark.json")
        self.llm = LLMRouter(self.config, cache=self.cache)
        self.reflex = ReflexEngine(self.config.data_dir / "learned_reflexes.json")
        self.mcp = MCPBridge(
            self.config.mcp_config_path,
            enabled=self.config.mcp_enabled,
            confirmation_callback=self._confirm_mcp_tool,
        )
        self.mcp_supervisor = MCPToolSupervisor(self.mcp)
        self.skills = SkillsLoader(
            base_dir=self.config.base_dir,
            skills_dir=self.config.skills_dir,
            drafts_dir=self.config.drafts_dir,
            logs_dir=self.config.logs_dir,
        )
        self.skills.load_all()
        self.self_healer = SelfHealingEngine(
            base_dir=self.config.base_dir,
            data_dir=self.config.data_dir,
            sandbox_dir=self.config.sandbox_dir,
            logs_dir=self.config.logs_dir,
            time_machine=self.time_machine,
            llm=self.llm,
            max_attempts=self.config.max_heal_attempts,
        )
        self.swarm = MultiAgentSwarm(self.llm, self.skills, mcp_bridge=self.mcp)
        self.builder = AutonomousBuilder(self.config.workspace_dir, self.llm)
        self.voice = VoiceEngine(self.config)
        self.bg_worker = BackgroundWorker(
            max_workers=3,
            on_complete=lambda job: self.voice.speak(f"Background task '{job['label']}' {job['status']}.", blocking=False),
        )
        self.proactive = ProactiveMonitor(
            interval_sec=self.config.proactive_interval_sec,
            on_alert=lambda msg: self.voice.speak(msg, blocking=False),
        )
        self.dashboard = StatusDashboard(
            host=self.config.dashboard_host,
            port=self.config.dashboard_port,
            snapshot_fn=self.get_status_snapshot,
            rollback_fn=lambda snapshot_id: self.brain.restore_snapshot(snapshot_id, confirmed=True),
            settings_get_fn=self._dashboard_get_settings,
            settings_save_fn=self._dashboard_save_settings,
            test_provider_fn=self._dashboard_test_provider,
            memory_prune_fn=self._dashboard_prune_memory,
            quit_fn=self.shutdown,
            voice_toggle_fn=self._dashboard_toggle_voice,
        )
        self.device_bridge = DeviceBridgeServer(
            host=self.config.device_bridge_host,
            port=self.config.device_bridge_port,
            inbox_dir=self.config.data_dir / "inbox",
            command_handler=self.handle_command,
            token=self.config.device_bridge_token,
        )
        self.hud = FloatingHUD(
            enabled=(self.config.hud_enabled and not self.headless),
            on_open_dashboard=lambda: self.handle_command("open dashboard"),
            on_open_settings=self._open_settings,
            on_quit=self.shutdown,
            on_toggle_listen=lambda: self.handle_command("/voice toggle"),
        )
        self.voice_ctrl = RealtimeVoiceController(
            command_handler=self.handle_command,
            tts_speak=lambda text: self.voice.speak_stream(text),
            tts_stop=self.voice.stop_speaking,
            tts_is_speaking=lambda: self.voice.speaking,
            status_callback=self.hud.update_voice_status,
            config=VoiceConfig(
                enabled=False,
                wake_word=self.config.voice_wake_word,
                language_mode=self.config.voice_language_mode,
                stt_provider=self.config.voice_stt_provider,
                allow_online_stt=self.config.voice_allow_online_stt,
                online_locale=self.config.voice_online_locale,
                whisper_model=self.config.voice_whisper_model,
                vosk_hi_path=str(self.config.base_dir / self.config.voice_vosk_hi_path),
                vosk_en_path=str(self.config.base_dir / self.config.voice_vosk_en_path),
                barge_in_enabled=self.config.voice_barge_in_enabled,
                dedup_window_sec=self.config.voice_dedup_window_sec,
                follow_up_window_sec=self.config.voice_follow_up_sec,
            ),
            cue_fn=lambda kind: self.brain.persona.pick_cue(kind, self.config.voice_language_mode),
        )
        self.brain = Brain(self.config, self.memory, self.reflex, mcp_bridge=self.mcp)
        self.brain.attach_runtime(BrainRuntime(
            llm=self.llm,
            rag=self.rag,
            dashboard=self.dashboard,
            time_machine=self.time_machine,
            skills=self.skills,
            self_healer=self.self_healer,
            swarm=self.swarm,
            builder=self.builder,
            mcp_supervisor=self.mcp_supervisor,
            voice=self.voice,
            voice_ctrl=self.voice_ctrl,
            hud=self.hud,
            benchmark=self.benchmark,
            headless=self.headless,
            skill_context=self._skill_context,
            status_snapshot=self.get_status_snapshot,
        ))
        if self.config.voice_auto_start:
            self.voice_ctrl.enable_listening()
        self._running = False

    def _confirm_mcp_tool(self, server_name: str, tool_name: str, arguments: dict) -> bool:
        """Ask for an explicit main-thread confirmation; background/voice calls fail closed."""
        if threading.current_thread() is not threading.main_thread() or not _has_interactive_stdin():
            return False
        _safe_print(
            f"[MCP CONFIRM] {server_name}::{tool_name}\n"
            + json.dumps(arguments, ensure_ascii=False, indent=2)
        )
        try:
            answer = input("Type YES to execute this MCP tool: ").strip()
        except (EOFError, KeyboardInterrupt, RuntimeError, OSError):
            return False
        return answer == "YES"

    def _skill_context(self) -> Dict[str, object]:
        return {
            "config": self.config,
            "time_machine": self.time_machine,
            "rag": self.rag,
            "llm": self.llm,
            "voice": self.voice,
            "builder": self.builder,
            "memory": self.memory,
        }

    def _open_settings(self) -> None:
        """Open the unified Dashboard & Control Center in the default browser."""
        self.dashboard.start(open_browser=True)

    def _dashboard_get_settings(self) -> Dict[str, object]:
        """Return non-secret settings and boolean provider state for the unified Dashboard."""
        return {
            "version": self.config.version,
            "providers": {
                "cerebras": bool(self.config.cerebras_api_key),
                "groq": bool(self.config.groq_api_key),
                "gemini": bool(self.config.gemini_api_key),
                "openrouter": bool(self.config.openrouter_api_key),
                "nvidia": bool(self.config.nvidia_api_key),
            },
            "ollama_model": self.config.ollama_model,
            "ollama_base_url": self.config.ollama_base_url,
            "tts_voice": self.config.tts_voice,
            "voice_wake_word": self.config.voice_wake_word,
            "voice_follow_up_sec": self.config.voice_follow_up_sec,
            "voice_language_mode": self.config.voice_language_mode,
            "voice_stt_provider": self.config.voice_stt_provider,
            "voice_barge_in_enabled": self.config.voice_barge_in_enabled,
            "voice_allow_online_stt": self.config.voice_allow_online_stt,
            "voice_auto_start": self.config.voice_auto_start,
            "hud_enabled": self.config.hud_enabled,
            "auto_heal": self.config.auto_heal,
            "auto_skill_synthesis": self.config.auto_skill_synthesis,
            "proactive_enabled": self.config.proactive_enabled,
            "mcp_enabled": self.config.mcp_enabled,
            "browser_auto_install": self.config.browser_auto_install,
            "auto_backup": self.config.auto_backup,
        }

    def _dashboard_save_settings(self, payload: Dict[str, object]) -> Dict[str, object]:
        """Persist API keys and preferences submitted from the unified Dashboard."""
        from core.secure_store import SecureCredentialStore
        from core.settings_ui import PROVIDERS

        env_path = self.config.base_dir / ".env"
        cred_store = SecureCredentialStore(self.config.base_dir)
        prov_by_id = {m["id"].lower(): (name, m) for name, m in PROVIDERS.items()}
        keys = payload.get("keys")
        if isinstance(keys, dict):
            for provider, raw_val in keys.items():
                pid = str(provider).strip().lower()
                entry = prov_by_id.get(pid)
                if not entry:
                    continue
                key = str(raw_val or "").strip()
                if not key:
                    continue
                _name, meta = entry
                cred_store.set_secret(meta["env"], key, mirror_env=True)
                setattr(self.config, meta["key_attr"], key)

        prefs = payload.get("prefs")
        if isinstance(prefs, dict):
            str_map = {
                "voice_wake_word": "VOICE_WAKE_WORD",
                "voice_language_mode": "VOICE_LANGUAGE_MODE",
                "tts_voice": "JARVIS_TTS_VOICE",
                "voice_follow_up_sec": "VOICE_FOLLOW_UP_SEC",
                "voice_stt_provider": "VOICE_STT_PROVIDER",
            }
            for attr, env_key in str_map.items():
                if attr in prefs:
                    val = str(prefs[attr] or "").strip()
                    if val:
                        if attr == "tts_voice":
                            from config import ensure_male_tts_voice
                            val = ensure_male_tts_voice(val)
                        if attr == "voice_follow_up_sec":
                            fval = max(0.0, float(val))
                            save_env_key(env_key, str(int(fval)), env_path)
                            setattr(self.config, attr, fval)
                        else:
                            save_env_key(env_key, val, env_path)
                            setattr(self.config, attr, val)
            bool_map = {
                "voice_auto_start": "VOICE_AUTO_START",
                "voice_barge_in_enabled": "VOICE_BARGE_IN_ENABLED",
                "voice_allow_online_stt": "VOICE_ALLOW_ONLINE_STT",
                "hud_enabled": "JARVIS_HUD_ENABLED",
                "auto_heal": "JARVIS_AUTO_HEAL",
                "auto_skill_synthesis": "JARVIS_AUTO_SKILL_SYNTHESIS",
                "proactive_enabled": "JARVIS_PROACTIVE_ENABLED",
                "mcp_enabled": "MCP_ENABLED",
                "browser_auto_install": "JARVIS_BROWSER_AUTO_INSTALL",
                "auto_backup": "JARVIS_AUTO_BACKUP",
            }
            for attr, env_key in bool_map.items():
                if attr in prefs:
                    val = bool(prefs[attr])
                    save_env_key(env_key, "true" if val else "false", env_path)
                    setattr(self.config, attr, val)

        self.reload_runtime_config()
        return {"ok": True, "settings": self._dashboard_get_settings()}

    def _dashboard_test_provider(self, provider: str, api_key: str = "") -> Dict[str, object]:
        """Test either a newly typed API key or the currently saved key for a provider."""
        from core.settings_ui import PROVIDERS, check_provider_connection

        pid = (provider or "").strip().lower()
        prov_by_id = {m["id"].lower(): (name, m) for name, m in PROVIDERS.items()}
        entry = prov_by_id.get(pid)
        if not entry:
            return {"ok": False, "detail": f"Unknown provider: {pid}"}
        prov_name, meta = entry
        key = (api_key or "").strip() or str(getattr(self.config, meta["key_attr"], "") or "").strip()
        if not key:
            return {"ok": False, "detail": "Not configured"}
        ok, detail = check_provider_connection(
            prov_name,
            key,
            gemini_api_version=self.config.gemini_api_version,
            model=getattr(self.config, meta["model_attr"], ""),
        )
        return {"ok": ok, "detail": detail}

    def _dashboard_toggle_voice(self) -> Dict[str, object]:
        """Toggle live voice listening directly from the unified Dashboard."""
        enabled = self.voice_ctrl.toggle_listening()
        return {"ok": True, "enabled": enabled, "voice": self.voice_ctrl.get_status()}

    def _dashboard_prune_memory(self) -> Dict[str, object]:
        """Trigger safe memory expiration pruning from the unified Dashboard."""
        res = self.memory.prune_expired()
        return {"ok": True, "result": res}

    def reload_runtime_config(self) -> None:
        """Refresh live LLM routing and voice config after Settings are saved."""
        self.llm.reload_config(self.config)
        if hasattr(self, "voice_ctrl"):
            self.voice_ctrl.cfg.wake_word = self.config.voice_wake_word
            self.voice_ctrl.cfg.language_mode = self.config.voice_language_mode
            self.voice_ctrl.cfg.stt_provider = self.config.voice_stt_provider
            self.voice_ctrl.cfg.allow_online_stt = self.config.voice_allow_online_stt
            self.voice_ctrl.cfg.barge_in_enabled = self.config.voice_barge_in_enabled
            self.voice_ctrl.cfg.follow_up_window_sec = self.config.voice_follow_up_sec

    def get_diagnostics_report(self) -> Dict[str, object]:
        """Return cross-platform hardware, audio, provider, and backup diagnostics."""
        return {
            "version": self.config.version,
            "platform": collect_platform_report(self.config.base_dir),
            "providers": self.llm.get_provider_status(),
            "voice": self.voice_ctrl.get_diagnostics() if hasattr(self, "voice_ctrl") else {},
            "backups": self.backup_mgr.list_backups()[:5],
            "log_file": str(self.log_path),
        }

    def get_status_snapshot(self) -> Dict[str, object]:
        return {
            "config": self.config.safe_summary(),
            "system": collect_system_metrics(),
            "skills": self.skills.list_skills(),
            "memory": self.memory.stats(),
            "rag": self.rag.stats(),
            "cache": self.cache.stats(),
            "usage": self.llm.usage,
            "providers": self.llm.get_provider_status(),
            "benchmark": self.benchmark.report(),
            "heal_history": self.self_healer.history(10),
            "snapshots": self.time_machine.list_snapshots(10),
            "background_jobs": self.bg_worker.list_jobs(10),
            "mcp_enabled": self.mcp.list_enabled_servers(),
            "mcp": self.mcp.get_status(),
            "mcp_supervisor": self.mcp_supervisor.get_mcp_status(),
            "voice": self.voice_ctrl.get_status() if hasattr(self, "voice_ctrl") else {"enabled": False},
        }

    def handle_command(self, raw_text: str) -> str:
        """Pass a user command to the central Brain router."""
        return self.brain.handle_command(raw_text)

    def run_self_test(self) -> Dict[str, object]:
        """Run local component diagnostics and return a structured report."""
        from skills.system_skill import get_time

        time_decision = self.brain.route("time kya hua")
        time_result = get_time()
        status_match = self.brain.route("system check")
        safety_result = classify_command("rm -rf /")
        rag_stats = self.rag.stats()
        rag_ready = isinstance(rag_stats, dict) and {"indexed_files", "indexed_chunks"} <= rag_stats.keys()
        skill_count = len(self.skills.list_skills())
        checks = {
            "time_reflex": (
                time_decision.route == "reflex"
                and time_decision.reflex_match is not None
                and time_decision.reflex_match.skill == "system_skill"
                and time_decision.reflex_match.action == "get_time"
                and bool(time_result.get("ok") and time_result.get("output"))
            ),
            "status_reflex": status_match.route == "core" and status_match.reflex_match is not None,
            "destructive_command_blocked": not safety_result.allowed,
            "rag_ready": rag_ready,
            "skills_loaded": skill_count,
        }
        ok = (
            checks["time_reflex"]
            and checks["status_reflex"]
            and checks["destructive_command_blocked"]
            and checks["rag_ready"]
            and skill_count > 0
        )
        return {"ok": bool(ok), "version": self.config.version, "checks": checks}

    def run_interactive(self) -> int:
        """Start the interactive voice/HUD and command-loop lifecycle."""
        self._running = True
        hud_started = False
        if not self.headless:
            hud_started = self.hud.start()
        if self.config.proactive_enabled and not self.headless:
            self.proactive.start()
        if self.mcp.enabled:
            mcp_status = self.mcp.connect_all()
            _safe_print("[MCP] " + json.dumps(mcp_status, ensure_ascii=False))
        if self.config.device_bridge_enabled:
            if self.device_bridge.start():
                hint = f" (token file: {self.device_bridge.token_path})" if self.device_bridge.token_path else ""
                _safe_print(f"[BRIDGE] Device bridge listening on {self.device_bridge.url}{hint}")
        if self.config.auto_update and self.config.github_repo:
            upd = check_for_update(self.config.github_repo, self.config.version)
            if upd.get("update_available"):
                _safe_print(f"[UPDATE] New JARVIS release available: v{upd.get('latest_version')} ({upd.get('release_url')})")

        _safe_print(f"JARVIS v{self.config.version} online! Cloud keys: {self.config.configured_cloud_providers() or ['offline-mode']}")
        try:
            # Windowless launch (e.g. Windows pythonw.exe via Launch_JARVIS.bat / toggle_jarvis.vbs)
            if not _has_interactive_stdin():
                voice_active = bool(self.voice_ctrl.get_status().get("enabled"))
                if not hud_started and not self.config.device_bridge_enabled and not voice_active:
                    return 0
                while self._running:
                    time.sleep(0.25)
                return 0

            _safe_print("Type a command (English/Hindi/Hinglish), 'dashboard', 'status', or 'exit'.")
            while self._running:
                try:
                    raw = input("\nYou > ").strip()
                except (EOFError, KeyboardInterrupt, RuntimeError, OSError):
                    break
                if not raw:
                    continue
                low = raw.lower()
                if low in {"exit", "quit", "bye"}:
                    break
                reply = self.handle_command(raw)
                if low in {
                    "status", "/status", "voice on", "/voice on", "voice off", "/voice off",
                    "voice status", "/voice status", "mcp status", "/mcp", "/mcp status",
                }:
                    _safe_print(reply)
                    continue
                self.hud.set_state("SPEAKING")
                try:
                    self.voice.speak(reply, blocking=True)
                finally:
                    self.hud.set_state("IDLE")
        finally:
            self.shutdown()
        return 0

    def shutdown(self) -> None:
        """Stop optional services and release runtime resources safely."""
        self._running = False
        if hasattr(self, "voice_ctrl"):
            self.voice_ctrl.shutdown()
        self.proactive.stop()
        self.hud.stop()
        self.dashboard.stop()
        self.device_bridge.stop()
        self.mcp.shutdown()
        self.bg_worker.shutdown()


def main() -> int:
    """Parse CLI options, construct the app, and select the requested run mode."""
    parser = argparse.ArgumentParser(description="JARVIS v4 Self-Healing Multi-Agent Assistant")
    parser.add_argument("--command", "-c", type=str, default="", help="Run a single command and exit")
    parser.add_argument("--self-test", action="store_true", help="Run built-in smoke self-test and exit")
    parser.add_argument("--diagnostics", action="store_true", help="Print cross-platform diagnostics JSON and exit")
    parser.add_argument("--headless", action="store_true", help="Disable GUI HUD and browser popups")
    parser.add_argument("--gui", action="store_true", help="Launch with floating HUD")
    args = parser.parse_args()

    app = JarvisApp(headless=args.headless and not args.gui)
    if args.diagnostics:
        _safe_print(json.dumps(app.get_diagnostics_report(), indent=2))
        app.shutdown()
        return 0
    if args.self_test:
        result = app.run_self_test()
        _safe_print(json.dumps(result, indent=2))
        app.shutdown()
        return 0 if result.get("ok") else 1
    if args.command:
        reply = app.handle_command(args.command)
        _safe_print(reply)
        app.shutdown()
        return 0
    try:
        return app.run_interactive()
    except Exception as exc:
        report = write_crash_report(app.config.logs_dir, 'run_interactive', exc)
        _safe_print(f'[CRASH] Unhandled error logged to {report}: {exc}')
        app.shutdown()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
