"""JARVIS desktop application composition and lifecycle.

This module wires configuration, core services, the Brain runtime, optional
voice/UI integrations, and the interactive or one-shot command entry points.
Keep feature implementation in its owning core module; this file coordinates
startup, dependency injection, and orderly shutdown.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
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
from core.background_workers import BackgroundWorkerPool  # noqa: E402
from core.benchmark import SelfBenchmark  # noqa: E402
from core.brain import Brain, BrainRuntime  # noqa: E402
from core.browser_agent import BrowserCoPilot  # noqa: E402
from core.builder import AutonomousBuilder  # noqa: E402
from core.cache import PromptCache  # noqa: E402
from core.dashboard import StatusDashboard  # noqa: E402
from core.desktop_window import DesktopTrayIcon, open_native_app_window  # noqa: E402
from core.device_bridge import DeviceBridgeServer  # noqa: E402
from core.experience import ExperienceManager  # noqa: E402
from core.hud import FloatingHUD  # noqa: E402
from core.logging_system import configure_structured_logging, write_crash_report  # noqa: E402
from core.platform_info import collect_platform_report  # noqa: E402
from core.llm_clients import LLMRouter  # noqa: E402
from core.memory import MemoryEngine  # noqa: E402
from core.memory_graph import PersonalMemoryGraph  # noqa: E402
from core.proactive import ProactiveMonitor, collect_system_metrics  # noqa: E402
from core.routines import CustomRoutineStore  # noqa: E402
from core.scheduler import MissionScheduler  # noqa: E402
from core.sound_cues import SoundCuePlayer  # noqa: E402
from core.rag import LocalRAG  # noqa: E402
from core.reflex import ReflexEngine  # noqa: E402
from core.safety import classify_command  # noqa: E402
from core.skills_loader import SkillsLoader  # noqa: E402
from core.time_machine import TimeMachine  # noqa: E402
from core.voice import RealtimeVoiceController, VoiceConfig, VoiceEngine  # noqa: E402
from core.workflows import WorkflowEngine  # noqa: E402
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
        if not self.headless and "JARVIS_VOICE_ENABLED" not in os.environ:
            self.config.voice_enabled = True
        self.log_path = configure_structured_logging(self.config.logs_dir)

        self.time_machine = TimeMachine(self.config.snapshots_dir)
        self.cache = PromptCache(self.config.data_dir / "jarvis.db")
        self.memory = MemoryEngine(
            db_path=self.config.data_dir / "jarvis.db",
            learned_reflexes_path=self.config.data_dir / "learned_reflexes.json",
        )
        self.memory_graph = PersonalMemoryGraph(self.config.data_dir / "jarvis.db")
        self.routines = CustomRoutineStore(self.config.data_dir / "jarvis.db")
        self.browser_agent = BrowserCoPilot(
            self.config.data_dir / "browser_profile",
            headless=self.headless,
        )
        self.experiences = ExperienceManager(
            db_path=self.config.data_dir / "jarvis.db",
            experiences_dir=self.config.data_dir / "experiences",
        )
        self.workflows = WorkflowEngine(self.config.data_dir / "workflows.json")
        self.rag = LocalRAG(self.config.knowledge_dir)
        self.rag.index()
        self.benchmark = SelfBenchmark(self.config.data_dir / "benchmark.json")
        self.llm = LLMRouter(self.config, cache=self.cache)
        self.reflex = ReflexEngine(self.config.data_dir / "learned_reflexes.json")
        self.skills = SkillsLoader(
            base_dir=self.config.base_dir,
            skills_dir=self.config.skills_dir,
            drafts_dir=self.config.drafts_dir,
            logs_dir=self.config.logs_dir,
            state_path=self.config.data_dir / "skills_state.json",
        )
        self.skills.load_all()
        self.swarm = MultiAgentSwarm(
            self.llm,
            self.skills,
            experience_manager=self.experiences,
            logs_dir=self.config.logs_dir,
        )
        self.builder = AutonomousBuilder(self.config.workspace_dir, self.llm)
        self.voice = VoiceEngine(self.config)
        self.sound_cues = SoundCuePlayer(enabled=(self.config.sound_cues_enabled and not self.headless))
        self.workers = BackgroundWorkerPool(max_workers=2, on_complete=self._on_background_job_complete)

        def _on_proactive_alert(msg: str) -> None:
            # Never interrupt the user with unsolicited RAM/CPU/Disk/normal-battery chatter.
            # Only speak out loud if battery is critically low (<= 12%).
            low = (msg or "").lower()
            if "battery" in low:
                m_pct = re.search(r"(\d+(?:\.\d+)?)\s*%", low)
                if m_pct and float(m_pct.group(1)) <= 12.0:
                    self.voice.speak(msg, blocking=False)
            logging.getLogger("jarvis").info("Proactive telemetry note (silent): %s", msg)

        self.proactive = ProactiveMonitor(
            interval_sec=self.config.proactive_interval_sec,
            on_alert=_on_proactive_alert,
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
            hud_toggle_fn=self._dashboard_toggle_hud,
            chat_fn=self._hud_submit_command,
            routine_delete_fn=self._dashboard_delete_routine,
            test_voice_fn=self._dashboard_test_voice,
            update_check_fn=self._dashboard_check_update,
        )
        self.tray = DesktopTrayIcon(
            enabled=not self.headless,
            icon_path=self.config.base_dir / "assets" / "jarvis.png",
            on_open_app=self._open_settings,
            on_toggle_voice=lambda: self.handle_command("/voice toggle"),
            on_quit=self.shutdown,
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
            on_submit_command=self._hud_submit_command,
            state_path=self.config.data_dir / "hud_state.json",
        )
        self.voice_ctrl = RealtimeVoiceController(
            command_handler=self._voice_handle_command,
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
                groq_api_key=self.config.groq_api_key,
                online_locale=self.config.voice_online_locale,
                barge_in_enabled=self.config.voice_barge_in_enabled,
                dedup_window_sec=self.config.voice_dedup_window_sec,
                follow_up_window_sec=self.config.voice_follow_up_sec,
                input_device=self.config.voice_input_device,
                tinyasr_cache_dir=str(self.config.data_dir / "models" / "tinyasr"),
            ),
            cue_fn=lambda kind, cmd="": self.brain.persona.pick_cue(kind, self.config.voice_language_mode, command=cmd),
            sound_cue_fn=self.sound_cues.play,
        )
        def _on_scheduler_notify(msg: str) -> None:
            if not self.headless:
                self.sound_cues.play("done")
                self.hud.show_toast(msg[:240])
            self.voice.speak(msg, blocking=False)

        self.scheduler = MissionScheduler(
            self.config.data_dir / "jarvis.db",
            on_notify=_on_scheduler_notify,
            on_execute_command=self.handle_command,
        )
        self.brain = Brain(self.config, self.memory, self.reflex)
        self.brain.attach_runtime(BrainRuntime(
            llm=self.llm,
            rag=self.rag,
            dashboard=self.dashboard,
            time_machine=self.time_machine,
            skills=self.skills,
            swarm=self.swarm,
            builder=self.builder,
            voice=self.voice,
            voice_ctrl=self.voice_ctrl,
            hud=self.hud,
            benchmark=self.benchmark,
            headless=self.headless,
            skill_context=self._skill_context,
            status_snapshot=self.get_status_snapshot,
            experiences=self.experiences,
        ))
        if self.config.voice_auto_start:
            self.voice_ctrl.enable_listening()
        self._running = False


    def _on_background_job_complete(self, job: Dict[str, object]) -> None:
        """Announce completed/failed background autonomous missions via chime, holo card, and voice."""
        is_ok = str(job.get("status") or "").lower() == "completed"
        title = str(job.get("title") or "Mission")
        output = str(job.get("output") or "").strip()
        err = str(job.get("error") or "").strip()
        msg = (output if is_ok else f"Background mission '{title}' fail hua: {err}").strip()
        if not msg:
            msg = f"Background mission '{title}' complete ho gaya, Boss."
        if not self.headless:
            self.sound_cues.play("done" if is_ok else "error")
            self.hud.show_toast(msg[:240])
            if self.config.voice_enabled:
                self.voice.speak(msg, blocking=False)

    def _voice_handle_command(self, raw_text: str, on_stream_sentence=None) -> str:
        """Handle a hands-free voice command with low-latency streaming TTS support."""
        return self.handle_command(raw_text, on_stream_sentence=on_stream_sentence)

    def _skill_context(self) -> Dict[str, object]:
        return {
            "config": self.config,
            "time_machine": self.time_machine,
            "rag": self.rag,
            "llm": self.llm,
            "voice": self.voice,
            "builder": self.builder,
            "memory": self.memory,
            "memory_graph": self.memory_graph,
            "routines": self.routines,
            "browser_agent": self.browser_agent,
            "skills": self.skills,
            "workflows": self.workflows,
            "scheduler": self.scheduler,
            "workers": self.workers,
            "sound_cues": self.sound_cues,
        }

    def _dashboard_delete_routine(self, routine_id: str | int) -> Dict[str, object]:
        ok = self.routines.delete_routine(routine_id)
        return {"ok": ok, "routines": self.routines.list_routines()}

    def _dashboard_test_voice(self) -> Dict[str, object]:
        """Play a quick sci-fi chime + male voice greeting to verify speakers & selected TTS voice."""
        if not self.headless:
            self.sound_cues.play("wake")
            self.voice.speak("Hello Boss! Main JARVIS bol raha hoon, audio systems online hain.", blocking=False)
        return {
            "ok": True,
            "voice": self.config.tts_voice,
            "detail": f"Voice test played ({self.config.tts_voice}).",
        }

    def _dashboard_check_update(self) -> Dict[str, object]:
        """Check GitHub Releases for a newer JARVIS Windows release."""
        return check_for_update(self.config.github_repo)

    def _open_settings(self) -> None:
        """Open JARVIS in a proper standalone native desktop app window."""
        if self.dashboard.start(open_browser=False):
            open_native_app_window(
                self.dashboard.url,
                title="JARVIS AI Assistant",
                data_dir=self.config.data_dir,
            )

    def _hud_submit_command(self, text: str) -> str:
        """Execute a command submitted directly from the Floating Orb Quick Command Bar."""
        reply = self.handle_command(text)
        if not text.strip().startswith("/"):
            try:
                self.voice.speak(reply, blocking=False)
            except Exception:
                pass
        return reply

    def _dashboard_get_settings(self) -> Dict[str, object]:
        """Return non-secret settings, boolean provider state, and masked key previews for the Dashboard."""
        from core.secure_store import mask_secret
        from core.win_startup import get_startup_enabled
        startup_on = get_startup_enabled() if os.name == "nt" else bool(self.config.start_with_windows)
        return {
            "version": self.config.version,
            "providers": {
                "cerebras": bool(self.config.cerebras_api_key),
                "groq": bool(self.config.groq_api_key),
                "gemini": bool(self.config.gemini_api_key),
                "openrouter": bool(self.config.openrouter_api_key),
                "nvidia": bool(self.config.nvidia_api_key),
            },
            "masked_keys": {
                "cerebras": mask_secret(self.config.cerebras_api_key),
                "groq": mask_secret(self.config.groq_api_key),
                "gemini": mask_secret(self.config.gemini_api_key),
                "openrouter": mask_secret(self.config.openrouter_api_key),
                "nvidia": mask_secret(self.config.nvidia_api_key),
            },
            "email_address": self.config.email_address,
            "email_configured": bool(self.config.email_address and self.config.email_app_password),
            "email_imap_host": self.config.email_imap_host,
            "email_smtp_host": self.config.email_smtp_host,
            "tts_voice": self.config.tts_voice,
            "voice_wake_word": self.config.voice_wake_word,
            "voice_follow_up_sec": self.config.voice_follow_up_sec,
            "voice_language_mode": self.config.voice_language_mode,
            "voice_stt_provider": self.config.voice_stt_provider,
            "voice_input_device": self.config.voice_input_device,
            "input_devices": RealtimeVoiceController.list_input_devices(),
            "voice_barge_in_enabled": self.config.voice_barge_in_enabled,
            "voice_allow_online_stt": self.config.voice_allow_online_stt,
            "voice_auto_start": self.config.voice_auto_start,
            "start_with_windows": startup_on,
            "hud_enabled": self.config.hud_enabled,
            "sound_cues_enabled": self.config.sound_cues_enabled,
            "proactive_enabled": self.config.proactive_enabled,
            "browser_auto_install": self.config.browser_auto_install,
            "auto_backup": self.config.auto_backup,
        }

    def _dashboard_save_settings(self, payload: Dict[str, object]) -> Dict[str, object]:
        """Persist API keys and preferences submitted from the unified Dashboard."""
        from core.secure_store import SecureCredentialStore
        from core.providers import PROVIDERS

        env_path = self.config.base_dir / ".env"
        cred_store = SecureCredentialStore(self.config.base_dir)
        prov_by_id = {m["id"].lower(): (name, m) for name, m in PROVIDERS.items()}
        keys = payload.get("keys")
        saved_keys: list[str] = []
        if isinstance(keys, dict):
            for provider, raw_val in keys.items():
                pid = str(provider).strip().lower()
                if pid == "email_app_password":
                    pwd = str(raw_val or "").strip()
                    if pwd and "•" not in pwd:
                        try:
                            cred_store.set_secret("JARVIS_EMAIL_APP_PASSWORD", pwd, mirror_env=True)
                            self.config.email_app_password = pwd
                            saved_keys.append("email")
                        except OSError as exc:
                            return {"ok": False, "error": f"Could not save email app password: {exc}"}
                    continue
                entry = prov_by_id.get(pid)
                if not entry:
                    continue
                key = str(raw_val or "").strip()
                if not key or "•" in key:
                    continue
                _name, meta = entry
                try:
                    cred_store.set_secret(meta["env"], key, mirror_env=True)
                    setattr(self.config, meta["key_attr"], key)
                    saved_keys.append(pid)
                except OSError as exc:
                    return {"ok": False, "error": f"Could not save {pid} key to {env_path}: {exc}"}

        prefs = payload.get("prefs")
        if isinstance(prefs, dict):
            str_map = {
                "voice_wake_word": "VOICE_WAKE_WORD",
                "voice_language_mode": "VOICE_LANGUAGE_MODE",
                "tts_voice": "JARVIS_TTS_VOICE",
                "voice_follow_up_sec": "VOICE_FOLLOW_UP_SEC",
                "voice_stt_provider": "VOICE_STT_PROVIDER",
                "email_address": "JARVIS_EMAIL_ADDRESS",
                "email_imap_host": "JARVIS_EMAIL_IMAP_HOST",
                "email_smtp_host": "JARVIS_EMAIL_SMTP_HOST",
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
            if "voice_input_device" in prefs:
                dev_val = str(prefs.get("voice_input_device") or "").strip()
                save_env_key("VOICE_INPUT_DEVICE", dev_val, env_path)
                self.config.voice_input_device = dev_val
            bool_map = {
                "voice_auto_start": "VOICE_AUTO_START",
                "voice_barge_in_enabled": "VOICE_BARGE_IN_ENABLED",
                "voice_allow_online_stt": "VOICE_ALLOW_ONLINE_STT",
                "start_with_windows": "JARVIS_START_WITH_WINDOWS",
                "hud_enabled": "JARVIS_HUD_ENABLED",
                "sound_cues_enabled": "JARVIS_SOUND_CUES_ENABLED",
                "proactive_enabled": "JARVIS_PROACTIVE_ENABLED",
                "browser_auto_install": "JARVIS_BROWSER_AUTO_INSTALL",
                "auto_backup": "JARVIS_AUTO_BACKUP",
            }
            for attr, env_key in bool_map.items():
                if attr in prefs:
                    val = bool(prefs[attr])
                    save_env_key(env_key, "true" if val else "false", env_path)
                    setattr(self.config, attr, val)
                    if attr == "start_with_windows":
                        from core.win_startup import set_startup_enabled
                        st_res = set_startup_enabled(val, base_dir=self.config.base_dir)
                        if not st_res.get("ok"):
                            return {"ok": False, "error": str(st_res.get("error") or "Startup toggle failed")}

        self.reload_runtime_config()
        if isinstance(prefs, dict) and "hud_enabled" in prefs and not self.headless:
            want_hud = bool(prefs["hud_enabled"])
            self.hud.enabled = want_hud
            if want_hud:
                self.hud.start()
            else:
                self.hud.stop()
        return {"ok": True, "settings": self._dashboard_get_settings()}

    def _dashboard_toggle_hud(self, desired_enabled: Optional[bool] = None) -> Dict[str, object]:
        """Turn the Floating Orb ON or OFF live from the Dashboard."""
        env_path = self.config.base_dir / ".env"
        currently_on = bool(self.hud._running) if not self.headless else bool(self.config.hud_enabled)
        want_on = (not currently_on) if desired_enabled is None else bool(desired_enabled)
        self.config.hud_enabled = want_on
        try:
            save_env_key("JARVIS_HUD_ENABLED", "true" if want_on else "false", env_path)
        except OSError:
            pass
        if not self.headless:
            self.hud.enabled = want_on
            if want_on:
                self.hud.start()
            else:
                self.hud.stop()
        return {
            "ok": True,
            "enabled": want_on,
            "running": bool(self.hud._running),
        }

    def _dashboard_test_provider(self, provider: str, api_key: str = "") -> Dict[str, object]:
        """Test either a newly typed API key or the currently saved key for a provider."""
        from core.providers import PROVIDERS, check_provider_connection

        pid = (provider or "").strip().lower()
        prov_by_id = {m["id"].lower(): (name, m) for name, m in PROVIDERS.items()}
        entry = prov_by_id.get(pid)
        if not entry:
            return {"ok": False, "detail": f"Unknown provider: {pid}"}
        prov_name, meta = entry
        typed = (api_key or "").strip()
        if "•" in typed:
            typed = ""
        key = typed or str(getattr(self.config, meta["key_attr"], "") or "").strip()
        if not key:
            return {"ok": False, "detail": "Not configured"}
        ok, detail = check_provider_connection(
            prov_name,
            key,
            gemini_api_version=self.config.gemini_api_version,
            model=getattr(self.config, meta["model_attr"], ""),
        )
        return {"ok": ok, "detail": detail}

    def _dashboard_toggle_voice(self, desired_enabled: Optional[bool] = None) -> Dict[str, object]:
        """Turn live voice listening ON or OFF directly from the unified Dashboard."""
        if desired_enabled is None:
            want_on = not bool(self.voice_ctrl.get_status().get("enabled"))
        else:
            want_on = bool(desired_enabled)
        if want_on:
            enabled = self.voice_ctrl.enable_listening()
            st = self.voice_ctrl.get_status()
            if not enabled:
                return {
                    "ok": False,
                    "enabled": False,
                    "error": str(st.get("detail") or "Microphone unavailable"),
                    "voice": st,
                }
            return {"ok": True, "enabled": True, "voice": st}
        self.voice_ctrl.disable_listening()
        return {"ok": True, "enabled": False, "voice": self.voice_ctrl.get_status()}

    def _dashboard_prune_memory(self) -> Dict[str, object]:
        """Trigger safe memory expiration pruning from the unified Dashboard."""
        res = self.memory.prune_expired()
        return {"ok": True, "result": res}

    def reload_runtime_config(self) -> None:
        """Refresh live LLM routing and voice config after Settings are saved."""
        self.llm.reload_config(self.config)
        self.config.wake_word = (self.config.voice_wake_word or "jarvis").strip().lower() or "jarvis"
        if hasattr(self, "sound_cues"):
            self.sound_cues.enabled = bool(self.config.sound_cues_enabled and not self.headless)
        if hasattr(self, "voice_ctrl"):
            self.voice_ctrl.cfg.wake_word = self.config.voice_wake_word
            self.voice_ctrl.cfg.language_mode = self.config.voice_language_mode
            self.voice_ctrl.cfg.stt_provider = self.config.voice_stt_provider
            self.voice_ctrl.cfg.allow_online_stt = self.config.voice_allow_online_stt
            self.voice_ctrl.cfg.groq_api_key = self.config.groq_api_key
            self.voice_ctrl.cfg.barge_in_enabled = self.config.voice_barge_in_enabled
            self.voice_ctrl.cfg.follow_up_window_sec = self.config.voice_follow_up_sec
            self.voice_ctrl.cfg.input_device = self.config.voice_input_device
            self.voice_ctrl._models_loaded = False

    def get_diagnostics_report(self) -> Dict[str, object]:
        """Return cross-platform hardware, audio, provider, and backup diagnostics."""
        return {
            "version": self.config.version,
            "platform": collect_platform_report(self.config.base_dir),
            "providers": self.llm.get_provider_status(),
            "voice": self.voice_ctrl.get_diagnostics() if hasattr(self, "voice_ctrl") else {},
            "log_file": str(self.log_path),
        }

    def get_status_snapshot(self) -> Dict[str, object]:
        missions = []
        if hasattr(self, "scheduler"):
            try:
                missions = self.scheduler.list_missions(active_only=True)[:10]
            except Exception:
                missions = []
        bg_jobs = []
        if hasattr(self, "workers"):
            try:
                bg_jobs = self.workers.list_jobs(limit=10)
            except Exception:
                bg_jobs = []
        return {
            "config": self.config.safe_summary(),
            "system": collect_system_metrics(),
            "skills": self.skills.list_skills(),
            "memory": self.memory.stats(),
            "experiences": self.experiences.stats(),
            "rag": self.rag.stats(),
            "cache": self.cache.stats(),
            "usage": self.llm.usage,
            "providers": self.llm.get_provider_status(),
            "benchmark": self.benchmark.report(),
            "snapshots": self.time_machine.list_snapshots(10),
            "missions": missions,
            "background_jobs": bg_jobs,
            "routines": self.routines.list_routines(limit=20) if hasattr(self, "routines") else [],
            "voice": self.voice_ctrl.get_status() if hasattr(self, "voice_ctrl") else {"enabled": False},
            "hud": {
                "enabled": bool(self.config.hud_enabled),
                "running": bool(self.hud._running) if hasattr(self, "hud") else False,
            },
        }

    def handle_command(self, raw_text: str, *, on_stream_sentence=None) -> str:
        """Pass a user command to the central Brain router."""
        if on_stream_sentence is not None:
            return self.brain.handle_command(raw_text, on_stream_sentence=on_stream_sentence)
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

    @staticmethod
    def _is_pid_running(pid: int) -> bool:
        """Check whether a numeric OS process ID is currently alive."""
        if pid <= 0:
            return False
        if pid == os.getpid():
            return False
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except OSError:
            return False

    def _acquire_instance_lock(self) -> bool:
        """Prevent duplicate GUI floating orbs when JARVIS is already running."""
        lock_path = self.config.data_dir / "jarvis_orb.lock"
        try:
            if lock_path.exists():
                raw = lock_path.read_text(encoding="utf-8").strip()
                if raw.isdigit() and self._is_pid_running(int(raw)):
                    return False
            lock_path.parent.mkdir(parents=True, exist_ok=True)
            lock_path.write_text(str(os.getpid()), encoding="utf-8")
            self._instance_lock_path = lock_path
            return True
        except OSError:
            return True

    def _release_instance_lock(self) -> None:
        lock_path = getattr(self, "_instance_lock_path", None)
        if lock_path is not None:
            try:
                if lock_path.exists() and lock_path.read_text(encoding="utf-8").strip() == str(os.getpid()):
                    lock_path.unlink(missing_ok=True)
            except OSError:
                pass
            self._instance_lock_path = None

    def run_interactive(self) -> int:
        """Start the interactive voice/HUD and command-loop lifecycle."""
        if not self.headless and not self._acquire_instance_lock():
            _safe_print("JARVIS is already running — opening Dashboard.")
            open_native_app_window(
                self.dashboard.url,
                title="JARVIS AI Assistant",
                data_dir=self.config.data_dir,
            )
            self.shutdown()
            return 0
        self._running = True
        hud_started = False
        dashboard_started = False
        if not self.headless:
            hud_started = self.hud.start()
            self.tray.start()
            dashboard_started = self.dashboard.start(open_browser=False)
            if dashboard_started:
                open_native_app_window(
                    self.dashboard.url,
                    title="JARVIS AI Assistant",
                    data_dir=self.config.data_dir,
                )
            if self.config.voice_enabled:
                def _greet_on_launch() -> None:
                    time.sleep(0.7)
                    if not self._running:
                        return
                    try:
                        just_provisioned = os.environ.get("JARVIS_JUST_PROVISIONED") == "1"
                        greeting = self.brain.build_startup_greeting(
                            runtime=self.brain.runtime,
                            just_provisioned=just_provisioned,
                        )
                        if greeting:
                            self.hud.set_state("SPEAKING", label="Speaking...")
                            self.hud.show_toast(greeting[:240])
                            self.voice.speak(greeting, blocking=True)
                    except Exception:
                        pass
                    finally:
                        if self._running:
                            if self.voice_ctrl.get_status().get("enabled"):
                                self.hud.set_state("LISTENING")
                            else:
                                self.hud.set_state("IDLE")
                threading.Thread(target=_greet_on_launch, name="jarvis-startup-greeting", daemon=True).start()
        if self.config.proactive_enabled and not self.headless:
            self.proactive.start()
        if not self.headless:
            self.scheduler.start()
        try:
            from skills.timer_skill import restore_pending_reminders
            restore_pending_reminders(self._skill_context())
        except Exception:
            pass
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
            # Windowless launch (e.g. Windows pythonw.exe via JARVIS.exe)
            if not _has_interactive_stdin():
                voice_active = bool(self.voice_ctrl.get_status().get("enabled"))
                if not hud_started and not dashboard_started and not self.config.device_bridge_enabled and not voice_active:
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
                    "voice status", "/voice status",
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
        if hasattr(self, "workers"):
            self.workers.shutdown()
        if hasattr(self, "browser_agent"):
            self.browser_agent.close()
        if hasattr(self, "voice") and hasattr(self.voice, "shutdown"):
            self.voice.shutdown()
        self.proactive.stop()
        if hasattr(self, "scheduler"):
            self.scheduler.stop()
        if hasattr(self, "tray"):
            self.tray.stop()
        self.hud.stop()
        self.dashboard.stop()
        self.device_bridge.stop()
        self._release_instance_lock()


def main() -> int:
    """Parse CLI options, construct the app, and select the requested run mode."""
    parser = argparse.ArgumentParser(description="JARVIS v5.9.1 Self-Healing Multi-Agent Assistant")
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
