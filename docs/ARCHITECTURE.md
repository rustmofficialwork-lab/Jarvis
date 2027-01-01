# JARVIS Architecture and Code Map

This document is a developer/AI-agent guide to the current repository. It describes code ownership, not a guarantee that every feature works on every operating system.

## 1. Application overview
JARVIS is a Python desktop assistant with a voice-first interaction model. The floating orb is its primary visible surface. The Brain routes requests. Skills and integrations perform actions. The LLM router handles cloud/local inference. Safety modules constrain execution.

The composition root is main.py. Configuration and runtime paths are centralized in config.py.

## 2. Request lifecycle

    User input
      Voice: microphone -> wake detection / speech recognition
      Text: CLI / command input
                 |
                 v
              main.py
                 |
                 v
             core/brain.py
                 |
       +---------+----------+----------+-----------+
       |         |          |          |           |
    reflex    skills      local RAG   agent      builder
       |         |          |          |           |
       +---------+----------+----------+-----------+
                           |
                     core/llm_clients.py
                           |
                 cloud / local / offline response
                           |
                 result and action verification
                           |
                 voice output + HUD + memory/logs

Exact routing is defined by Brain.route() and Brain.handle_command(). Read those methods before changing intent routing.

## 3. Startup and shutdown

| File | Responsibility |
|---|---|
| main.py | Main composition root, CLI flags, command loop, lifecycle and shutdown |
| core/supervisor.py | Supervised launch and recovery wrapper |
| Start_JARVIS.bat | Windows source launcher |
| Launch_JARVIS.bat | Windows windowless/HUD launch helper |
| bootstrap_launcher.py | Windows first-run private Python runtime provisioning and setup UI |
| bootstrap.py | Creates defaults/directories and installs declared requirements |
| start.sh | macOS/Linux source launcher |
| scripts/build_windows.ps1 | Windows frozen build workflow |
| installer/windows/jarvis_setup.iss | Inno Setup configuration |

Typical lifecycle: launcher -> bootstrap/config -> main.py constructs services -> Brain runtime is attached -> optional voice/HUD/dashboard/MCP/background services start -> orderly shutdown releases UI/audio/network resources. For exact ordering inspect JarvisApp.__init__, JarvisApp.shutdown and main() in main.py.

## 4. Core module map

| Module | Responsibility | Main interfaces |
|---|---|---|
| config.py | Environment/config loading, defaults and runtime folders | JarvisConfig, load_dotenv_file, save_env_key, ensure_directories |
| core/brain.py | High-level intent routing and orchestration | Brain, BrainRuntime, RouteDecision |
| core/reflex.py | Deterministic quick/offline English/Hindi/Hinglish commands | ReflexEngine, ReflexMatch |
| core/llm_clients.py | Provider requests, priority/fallback, cooldown, cache and usage | LLMRouter, LLMResponse |
| core/agents.py | Plan/execute/verify agent workflow with duplicate-call guards, run deadlines, and turn traces | PlannerAgent, CoderAgent, OperatorAgent, VerifierAgent, MultiAgentSwarm |
| core/skills_loader.py | Skill discovery, lifecycle state (enabled/available), schema validation, execution and synthesis | SkillsLoader |
| core/safety.py | Command risk classification, code validation, immutable targets and audit log | SafetyVerdict, classify_command, validate_generated_code |
| core/desktop_automation.py | Native app launch, guarded CLI, GUI input and browser extraction | open_application, run_safe_cli, gui_click, gui_type |
| core/voice.py | Speech output, interruptible playback, file transcription and voice PIN/biometrics | VoiceEngine, VoiceBiometrics |
| core/realtime_voice.py | Microphone capture, wake detection, transcription, command forwarding and diagnostics | RealtimeVoiceController, VoiceConfig |
| core/hud.py | Floating orb, voice state, drag and Settings menu | FloatingHUD |
| core/settings_ui.py | Local API key settings and provider connection tests | SettingsWindow, check_provider_connection |
| core/memory.py | Conversation history, preferences, temporary TTL context, episodes, recall and corrections | MemoryEngine |
| core/experience.py | Bounded procedural experience memory (SQLite + Markdown) with lexical matching | ExperienceManager |
| core/cache.py | Persistent SQLite response cache | PromptCache |
| core/rag.py | Local knowledge indexing and BM25 retrieval | LocalRAG |
| core/vision.py | Screenshot capture and multimodal screen analysis | capture_screenshot, analyze_screen |
| core/mcp_bridge.py | MCP server lifecycle, auth, allow-lists, schemas and validated calls | MCPBridge |
| core/supervisor.py | Process-level launch supervision and missing-module recovery | run_supervised, MCPToolSupervisor |
| core/time_machine.py | File snapshots and rollback | TimeMachine |
| core/builder.py | Generates project files into workspace with safety/syntax checks | AutonomousBuilder |
| core/proactive.py | Periodic system metrics and throttled alerts | ProactiveMonitor |
| core/benchmark.py | Component latency/success statistics | SelfBenchmark |
| core/dashboard.py | Optional localhost status dashboard | StatusDashboard |
| core/device_bridge.py | Token-authenticated local network/device HTTP bridge | DeviceBridgeServer |
| core/workflows.py | Voice-triggered automation protocols and custom routines | WorkflowEngine |

## 5. Skills map

Skills are feature adapters loaded by core/skills_loader.py. Keep skill interfaces small and return structured dictionaries with explicit success/error information.

| File | Purpose |
|---|---|
| skills/system_skill.py | Time/date, system status, app launch, volume, lock and screenshot |
| skills/files_skill.py | List/read/search and guarded folder organization |
| skills/web_skill.py | Open URLs, fetch/extract page text, and live web search |
| skills/timer_skill.py | Background timers and reminders |
| skills/vision_skill.py | Screen-analysis adapter |
| skills/rag_skill.py | Knowledge reindex and search adapter |
| skills/developer_skill.py | Syntax checks, Git status and builder adapter |
| skills/productivity_skill.py | Safe AST math calculator, persistent SQLite to-dos, and clipboard |
| skills/workflow_skill.py | Built-in and custom voice automation protocols |
| skills/drafts/ | Draft/generated skills; inspect loader policy before promotion |

## 6. Model and API configuration

### Cloud API mode (no local Ollama model)
- Local Ollama model integration has been removed. Legacy `ollama` entries in `PROVIDER_ORDER` are ignored by `JarvisConfig.from_env()`.

### Cloud provider paths
The code includes provider paths for Cerebras, Groq, Gemini, OpenRouter, NVIDIA and OpenAI. Provider priority is configuration-driven. core/llm_clients.py owns calls, timeouts, fallback, cooldown and usage tracking. core/settings_ui.py owns key entry and connection checks. Code support does not mean a provider is configured, reachable or live-tested.

## 7. Runtime data and configuration

| Path | Purpose |
|---|---|
| .env | Local credentials and overrides; never commit |
| .env.example | Safe variable template |
| data/mcp_servers.json | Local MCP server configuration; never commit private tokens |
| data/memory.db | Persistent conversation/memory database |
| knowledge/ | User documents indexed by local RAG |
| models/ | User-provided local voice assets/models |
| voice_cues/ | Optional voice cue assets |
| workspace/ | Generated project output |
| logs/ | Runtime logs and diagnostics |
| sandbox/ | Temporary/candidate files used by repair workflows |
| snapshots/ | Time-Machine backups |

Runtime directory creation is centralized in config.py/bootstrap. Confirm actual configured paths before moving or deleting runtime data.

## 8. Safety boundaries
- core/safety.py is a protected policy module; self-healing/generated edits must not modify protected files.
- MCP is opt-in. Tools must be explicitly allow-listed and arguments schema-validated. Some tools require confirmation.
- Desktop commands must use guarded automation/skill routes. Do not add arbitrary shell execution from model output.
- Destructive file changes need a successful rollback snapshot and confirmation where required.
- Treat screen contents, web pages, MCP results and generated code as untrusted input.
- Keep secrets out of logs, prompts, tests and repository history.

## 9. Tests and CI

| Test file | Coverage |
|---|---|
| tests/test_core_foundation.py | Config/bootstrap, safety, Time-Machine, memory/cache/RAG/benchmark |
| tests/test_intelligence_and_agents.py | Brain/reflex/LLM, skills, self-healing, agents, background worker, MCP and voice PIN |
| tests/test_end_to_end.py | Offline orchestrator integration |
| tests/test_v3_regressions.py | Dashboard, automation, device bridge, MCP and voice regressions |
| tests/test_v4_regressions.py | v4 regression coverage |

Run:
    python -m compileall -q .
    python -m unittest discover -s tests -v

### Last audited CI result
For commit ef12d2620536f96c47b5af302733467ceed989de (27 December 2026), CI ran 70 tests: 69 passed and one failed. The failing test was test_voice_model_loading_never_downloads_models; it expected local_files_only=True but observed False.

The Windows installer workflow stopped at the regression-test stage, so the frozen app and installer were not built in that run. Recheck GitHub Actions before relying on this historical result.

## 10. Platform support reality
Windows has dedicated launcher, bootstrap and installer scripts. macOS/Linux have a generic start.sh; some modules contain platform-specific branches. This does not prove full platform parity. Do not claim every laptop is supported until each OS has install, first-run, voice input/output, orb UI, safe automation, update and shutdown tests.

## 11. Where to start for common changes
- Command routing: core/brain.py -> core/reflex.py -> relevant skill -> Brain tests.
- API provider: config.py -> core/llm_clients.py -> core/settings_ui.py -> .env.example -> provider tests.
- Voice capture: core/realtime_voice.py -> core/voice.py -> main.py lifecycle -> voice tests.
- Orb/UI: core/hud.py -> main.py callbacks/lifecycle -> HUD and platform smoke tests.
- Automation action: core/safety.py -> core/desktop_automation.py -> skills adapter -> Brain routing -> safety tests.
- Memory: core/memory.py -> core/brain.py context use -> memory tests.
- MCP: data/mcp_servers.example.json -> core/mcp_bridge.py -> Brain/agent wiring -> MCP tests.
- Packaging: launcher/bootstrap -> .github/workflows -> build scripts -> actual OS install/smoke tests.
