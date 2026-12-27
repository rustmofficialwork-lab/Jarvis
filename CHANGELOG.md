# Changelog

## [5.5.0] - 2026-12-27 (JARVIS-ADVANCED)

### Added
- **Conversational Presence & Persona Engine (`core/persona.py`)**:
  - Instant listening, thinking, acknowledgment, and calm error cues in English, Hinglish, and Hindi (Devanagari).
  - Mood-aware humor/tone rules (`style_prompt_rules()`): zero jokes during errors, urgent commands, or destructive confirmations.
  - Restraint gate (`should_add_tip()`) for brief natural 1-line advice without lecturing.
  - Anti-repetition rotation deque preventing consecutive repeat phrases.
- Wired `PersonaEngine` into `Brain.build_system_prompt()`.
- **Tests (`tests/test_persona.py`)**: 5 new automated tests verifying language detection, cue formatting, anti-repetition rotation, tip restraint, and mood-aware prompt rules.

## [5.4.0] - 2026-12-27 (JARVIS-ADVANCED)

### Added & Upgraded
- **Streaming Voice TTS (`core/voice.py`)**: Added `split_sentences()` (supports English & Devanagari `।`) and `speak_stream()` with immediate barge-in interruption handling.
- **Test-First Self-Healing (`core/evolution.py`)**: Added `repro_test_code` verification — AST-checks the repro test, confirms it fails pre-patch, applies via `SelfHealingEngine` with Time-Machine snapshot, verifies post-patch with `-B` (no stale `.pyc` cache), and auto-rolls back if post-patch repro fails.
- **Hybrid BM25 RAG (`core/rag.py`)**: Enhanced existing BM25 scorer with exact multi-word phrase boost (`1.35x`), gentle file-recency tie-breaker, and `citation` metadata (`source#chunk-N`).
- **Evolution & Telemetry Reflex Triggers (`core/reflex.py`)**: Added English/Hinglish triggers for `evolution_audit`, `evolution_proposals`, and `provider_telemetry`.
- **Verified Multi-Turn Tool-Use Loop (`core/agents.py`)**: Added `MultiAgentSwarm.run_verified_loop()` (Observe → Act → Verify → Adapt) supporting fallback steps, bounded timeouts, and immediate confirmation/block stops.
- **Tests (`tests/test_v5_4_upgrades.py`)**: 5 new automated tests covering all v5.4.0 upgrades (**102/102 passing**).

## [5.3.0] - 2026-12-27 (JARVIS-ADVANCED)

### Added
- **30-Command Multilingual Eval Benchmark (`scripts/eval_benchmark.py`)**: Tests English, Hindi (Devanagari), and Hinglish routing/intent accuracy and p50/p95 latency (30/30 passing: 100.0% intent, 100.0% task-type).
- **Live Setup & Voice Readiness Verifier (`scripts/verify_live_setup.py`)**: Checks `.env` configuration, all 5 cloud providers, pinned local `qwen2.5:1.5b`, Vosk model presence, barge-in setting, and MCP config without exposing secrets. Supports `--probe` for real network checks.
- **GitHub Actions CI (`.github/workflows/ci.yml`)**: Automated compile check, unittest suite, 30-command eval benchmark, offline setup check, and basic secret-leak scan on push/PR.
- **Suite Verification Tests (`tests/test_v5_3_suite.py`)**: Validates eval benchmark, offline setup verifier, `data/mcp_servers.example.json` schema, and CI workflow presence.

## [5.2.0] - 2026-12-27 (JARVIS-ADVANCED)

### Added
- **Controlled Self-Evolution & Auto-Upgrade Engine (`core/evolution.py`)**: Reuses `SelfHealingEngine`, `TimeMachine`, `LLMRouter`, and immutable safety checks to run `audit_health()`, register tracked bug-fix/skill proposals (`propose_upgrade()`), verify candidates in sandbox (AST safety audit + `py_compile` + optional tests), require explicit confirmation + snapshot before applying (`approve_and_apply()`), and support one-step `rollback_last()`.
- **Tests (`tests/test_evolution_engine.py`)**: 6 new tests verifying health/syntax audits, immutable/outside-path blocking, confirmation gating, AST rejection of unsafe draft skills, verified patch application, and rollback.

## [5.1.0] - 2026-12-27 (JARVIS-ADVANCED)

### Upgraded
- **Task-Aware Multi-API Routing (`core/llm_clients.py`)**: Added `classify_request()` (`simple`, `reasoning`, `coding`, `research`, `tool_execution`, `local_offline`), `select_provider_order()` using task affinity and measured EWMA latency (with proper healthy/measured/unmeasured tuple sorting), adaptive per-task timeouts, response validation before caching, and thread-safe per-provider telemetry (`success_count`, `failure_count`, `consecutive_failures`, `last_error`) exposed in `get_provider_status()`. Included `openai` in the bounded cloud fallback budget. Preserved all 5 cloud providers (`cerebras`, `groq`, `gemini`, `openrouter`, `nvidia`) and pinned local `qwen2.5:1.5b`.
- **AI Brain Intent & Uncertainty (`core/brain.py`)**: Added `intent_type`, `task_type`, and `confidence` to `RouteDecision`; added English/Hindi/Hinglish (Devanagari) `classify_intent()` (with explicit `search` prioritized over `coding` terms); added `detect_uncertainty()`; dynamically injected `self.config.version` into the system prompt; propagated `task_type` into `LLMRouter.generate()`.
- **Multi-Agent Swarm Specialists & Timeouts (`core/agents.py`)**: Added `AgentResult`, `ResearchAgent`, and read-only `DiagnosticsAgent`; added bounded `step_timeout_sec` execution in `MultiAgentSwarm.run()` so timed-out steps halt cleanly without automatic retry.
- **Memory Management (`core/memory.py`)**: Added 30-day duplicate episode detection, `list_episodes()`, `delete_episode()`, `delete_preference()`, `clear_short_term()`, and `prune_expired()` (preserving `user_correction` entries).
- **Version Alignment**: Aligned version to `5.1.0` across `version.json`, `config.py`, `bootstrap.py`, `updater.py`, `core/mcp_bridge.py` (`clientInfo` now reads `version.json`), and `installer/windows/jarvis_setup.iss`. Immutable core files (`core/safety.py`, `core/supervisor.py`) were left untouched.

### Verification
- Automated unit & regression tests: **87 passed, 0 failed** (`tests/test_v5_1_upgrades.py` added with 7 new tests).
- Syntax check: `python3 -m compileall -q .` clean.

## [5.0.0] - 2026-12-27 (JARVIS-ADVANCED)

### Fixed
- **Headless / Cross-platform startup crash (`main.py`, `core/settings_ui.py`)**: Replaced hard top-level `import tkinter` with lazy imports so `main.py` and test suites run cleanly on Linux servers/headless setups without `python3-tk`.
- **Double `tk.Tk()` event-loop bug (`core/settings_ui.py`)**: Now creates a `tk.Toplevel()` when an active Tk root exists (e.g., opened from the floating orb HUD).
- **Gemini API key header leak (`core/settings_ui.py`)**: Switched provider connection test from `?key=...` URL query parameter to `x-goog-api-key` header and aligned endpoint version with `config.gemini_api_version`.
- **Show/Hide button label (`core/settings_ui.py`)**: Now toggles cleanly between `SHOW` and `HIDE`.
- **Offline voice download leak (`core/realtime_voice.py`)**: Fixed `WhisperModel(..., local_files_only=False)` to `local_files_only=True` and `OpenWakeWordModel(..., download_models=False)`.
- **OpenAI REST timeout (`core/llm_clients.py`)**: Added explicit `timeout=8` to the legacy OpenAI REST fallback.
- **Config version & summary drift (`config.py`)**: Aligned default version to `5.0.0`, added missing `cerebras` model to `safe_summary()`, and updated default `provider_order` to the 5 requested cloud providers (`cerebras,groq,gemini,openrouter,nvidia`) plus pinned local `ollama` (`qwen2.5:1.5b`) and `offline`.

### Added
- **`core/platform_info.py`**: Cross-platform OS, CPU, RAM, disk, audio device, GUI capability, and local Ollama (`qwen2.5:1.5b`) detector + profile recommender.
- **`core/secure_store.py`**: Credential storage abstraction supporting OS keyring (`keyring`), encrypted local Fernet vault (`cryptography`), and owner-only `.env` fallback (`0o600`), plus `mask_secret()`.
- **`core/logging_system.py`**: Rotating structured JSONL logger with automatic API key/token/password redaction, sanitized crash reports (`logs/crashes/`), and `PerfTimer`.
- **`core/backup.py`**: Verified ZIP backup manager for `data/` and `knowledge/` with SHA-256 manifest checking and retention pruning.
- **Live LLM health checks & status (`core/llm_clients.py`)**: Added `health_check()`, `get_provider_status()`, `reload_config()`, latency EWMA tracking, `cerebras` cost estimate, and human-readable HTTP error formatting.
- **Voice-first upgrades (`core/voice.py`)**: Automatic Devanagari Hindi voice switching in `edge-tts` (`hi-IN-SwaraNeural`), zero-dependency OS-native offline TTS fallbacks (macOS `say`, Linux `espeak-ng`/`spd-say`, Windows SAPI), Hindi Devanagari wake-word matching (`जार्विस`), and locale forwarding to optional online STT.
- **Cross-platform automation & vision (`core/desktop_automation.py`, `core/vision.py`, `skills/system_skill.py`)**: macOS `open -a` app launching, expanded macOS/Linux app aliases, `gui_hotkey()`, `gui_scroll()`, macOS/Linux CLI screenshot fallbacks, cross-platform `set_volume()` & `lock_pc()`, and `allow_install=False` default guard on Playwright Chromium downloads.
- **Multi-agent step chaining (`core/agents.py`)**: Passes previous step outputs to subsequent steps and halts immediately (without retrying) when a step returns `blocked` or `needs_confirmation`.
- **Redesigned Holographic Orb (`core/hud.py`)**: Dual counter-rotating orbital arcs, pulsing core, 10 orbiting particles, cross-platform transparency (Windows/macOS/Linux), macOS `<Button-2>` right-click support, and expanded menu (`Toggle Listening`, `Settings`, `Open Dashboard`, `Quit JARVIS`).
- **Tabbed Control Center (`core/settings_ui.py`)**: 4-tab futuristic dark-cyan UI (`Cloud APIs`, `Voice`, `Automation & Permissions`, `Diagnostics & Privacy`) with live backup trigger and pinned `qwen2.5:1.5b` card.
- **Cross-platform installers**: `scripts/install_linux.sh`, `scripts/install_macos.sh`, updated `installer/windows/jarvis_setup.iss` (`5.0.0`).
- **CLI diagnostics**: `python3 main.py --diagnostics`.
- **Test suite expansion**: `tests/test_v5_advanced.py` (10 new unit/integration tests).
