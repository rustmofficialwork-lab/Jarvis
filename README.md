# JARVIS v4 — Self-Healing, Multi-Agent Voice Assistant


## Developer and AI Agent Guide

Before changing the code, read [AGENTS.md](AGENTS.md) for repository rules and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the complete module map, startup flow, service ownership, safety boundaries and test locations. These documents are the recommended starting point for any AI coding agent.

A clean, modular AI assistant that can run offline after setup (with zero API keys) and scales up with Gemini, Groq, OpenAI, or local Ollama, voice, screen vision, MCP servers, and autonomous project building. The Windows installer provisions its own Python runtime and dependencies on first launch.

## Quick Start (Zero-Touch)

- **Windows installer**: Install `JARVIS-Setup.exe`, then launch JARVIS. On first launch it downloads a private Python runtime (including Tk support) and installs the AI, voice, vision, browser, automation, and MCP packages automatically. No system Python installation is required. Internet is required for this one-time setup; later launches reuse the installed runtime and only update packages when the requirements change.
- **Windows from source**: Double-click `Start_JARVIS.bat` (checks Python 3.10+, creates `.venv`, runs `bootstrap.py`, launches `core.supervisor`).
- **Silent HUD Launch (Windows)**: Double-click `Launch_JARVIS.bat` or `toggle_jarvis.vbs`.
- **macOS / Linux**: Run `./start.sh`.
- **Single command / smoke test**:
  ```bash
  python main.py --self-test
  python main.py --headless -c "time kya hua"
  python main.py --headless -c "build a neon game"
  ```

## On-Demand Model and Browser Setup

The Windows first-run setup installs the declared Python packages automatically. Large assets are downloaded only when their feature is first used: the Whisper speech model and openWakeWord model download after the user explicitly enables microphone listening; Playwright Chromium downloads on the first browser-automation task. These assets are cached for later launches and are not packed into the installer. Vosk language-model directories remain user-provided when Vosk is selected. Check voice readiness with `voice doctor`; missing model/setup failures are reported instead of silently claiming voice is ready.
The recent conversation window is stored in the local `data/memory.db` database across restarts; credential-like turns are excluded.

## MCP Tools (Optional)

MCP is disabled by default. The official MCP Python SDK v2 requires Python 3.11 or newer; JARVIS's core CLI can still run without the optional MCP package.

1. Install optional dependencies: `pip install -r requirements-optional.txt`.
2. Copy `data/mcp_servers.example.json` to `data/mcp_servers.json` if bootstrap has not created it.
3. Set `MCP_ENABLED=true` in your local `.env` and set the top-level `"enabled"` field in `data/mcp_servers.json` to `true`.
4. Enable only the server you intend to use. Add its exact tool names to `allowed_tools`; use `agent_permissions` to restrict the Brain and Operator agents. Servers and tools remain disabled unless explicitly enabled and allow-listed.
5. Keep API tokens in environment variables referenced by `token_env`; do not put secrets in the JSON file or commit local `.env` / `data/mcp_servers.json`.

Supported transports: stdio and Streamable HTTP through MCP SDK v2, plus legacy SSE for compatible servers. HTTP endpoints must use HTTPS; plain HTTP is accepted only for loopback addresses. Authentication supports bearer tokens from environment variables, OAuth client credentials, and browser-based OAuth on Streamable HTTP. Client-credentials tokens remain in memory as provided by the SDK. For encrypted tokens persisted between runs, configure `auth.type: "oauth_browser"`; set `MCP_OAUTH_STORE_KEY` in the local `.env` to a 64-character hex key generated once with `python -c "import secrets; print(secrets.token_hex(32))"`. Keep this key private and separate from the token-store directory. The SDK's `FileOAuthStore` encrypts browser-OAuth tokens; if the key is missing or invalid, JARVIS refuses to start that OAuth connection.

Commands:
- `mcp status` — connection and error status.
- `mcp check` — actively probes enabled MCP servers and reports connection errors.
- `voice doctor` — checks optional voice dependencies and model-folder readiness without opening the microphone.
- `voice on`, `voice off`, and `voice status` — manage microphone listening through the Brain.
- `status` — show the current application status snapshot.
- `mcp tools` — tools allowed for the Brain agent.
- `/mcp call server::tool {"key":"value"}` — explicitly call an allow-listed tool.
- Add `--confirm` only after reviewing arguments for a tool listed in `require_confirmation_tools`.
- `/restore snapshot ID --confirm` — restore a listed Time-Machine snapshot after reviewing the affected files.

When enabled, the Brain can select an allow-listed MCP tool for a request. Tool arguments are schema-validated before execution. Tools listed in `require_confirmation_tools` are never auto-run by the Brain; they require an explicit CLI confirmation command.

## Local Model and API Keys (Optional)\n\n- **Only local model:** `Qwen 2.5 1.5B` (`qwen2.5:1.5b`) through Ollama. JARVIS pins this model and ignores legacy `OLLAMA_MODEL` overrides. Install that exact model in Ollama before using local inference.\n- Cloud providers (such as Cerebras and Groq) are separate API services; they do not change the selected local model.\n\n## API Keys and Providers (Optional)

The provider implementations are maintained in config.py and core/llm_clients.py. The Settings window is implemented in core/settings_ui.py.

Cloud provider paths currently include Cerebras, Groq, Gemini, OpenRouter and NVIDIA. OpenAI also remains as an additional supported provider path. Provider priority is configurable; JARVIS should use one provider for a request and move to the next eligible provider only when fallback conditions are met.

The local Ollama model is separately pinned to Qwen 2.5 1.5B (qwen2.5:1.5b). Cloud API selection does not change the local model. Keep real keys in the local .env file only; never commit credentials.

## Architecture — 8 Core Pillars

1. **Voice & Floating HUD** (`core/voice.py`, `core/hud.py`): Wake word, multilingual STT, Edge-TTS/pyttsx3 with barge-in interrupt, lightweight voice biometrics/PIN gate, and single holographic floating orb (rotating orbital rings, glowing core and state-reactive colors) (`IDLE`, `LISTENING`, `THINKING`, `SPEAKING`).
2. **Multi-Model Hybrid Brain** (`core/llm_clients.py`, `core/reflex.py`, `core/brain.py`, `core/cache.py`): Instant English/Hindi/Hinglish offline reflex layer, adaptive tone, SQLite response cache, rate-limit cooldown, and automatic provider fallback.
3. **Self-Learning, Memory, RAG & Benchmarking** (`core/memory.py`, `core/rag.py`, `core/skills_loader.py`, `core/benchmark.py`): 3-layer SQLite memory, automatic offline reflex promotion after 3+ repeats, pure-Python BM25 local RAG over `knowledge/`, sandboxed dynamic skill synthesis, and latency/failure benchmarking.
4. **Immutable Safety & Self-Healing** (`core/safety.py`, `core/supervisor.py`, `core/self_healing.py`, `core/time_machine.py`): AST safety validation, protected immutable core files, 5-step sandbox auto-fix loop, circuit-breaker supervisor, and one-command Time-Machine rollback.
5. **Multi-Agent Swarm, Vision & Automation** (`core/agents.py`, `core/vision.py`, `core/desktop_automation.py`, `core/background_worker.py`, `core/proactive.py`, `core/device_bridge.py`): Planner/Coder/Operator/Verifier swarm, screen vision, hybrid OS/Playwright automation, thread-pool worker, proactive health alerts, and token-authenticated phone/LAN bridge.
6. **Autonomous Builder** (`core/builder.py`): Turns ideas into multi-file websites, playable HTML5 games, or Python tools inside `workspace/` (with LLM generation + offline starter templates + safety/syntax verification).
7. **MCP Bridge & Live Status Dashboard** (`core/mcp_bridge.py`, `core/dashboard.py`): Policy-controlled MCP SDK client for stdio, Streamable HTTP and legacy SSE (`data/mcp_servers.json`) and zero-dependency localhost dashboard (`http://127.0.0.1:8765`) with CSRF-protected rollback controls.
8. **GitHub-Ready Zero-Touch Setup** (`Start_JARVIS.bat`, `start.sh`, `bootstrap.py`, `updater.py`, `.gitignore`): Safe `.gitignore` excluding secrets/data/models, auto-config bootstrap, and optional release checker (`JARVIS_GITHUB_REPO`).

## Run Automated Tests

```bash
python -m unittest discover -s tests -v
```

## v4.0.3 Setup Fixes
- Replaced the 188 MB self-contained application bundle with a lightweight Windows launcher and source payload.
- Added first-run download of a private Python runtime and automatic installation of all declared Python dependencies; no system Python or manual pip setup is required.
- Added setup progress, actionable failure messages, dependency fingerprinting, and runtime reuse on later launches.

## v4.0.1 Fixes
- Fixed silent windowless GUI launch (`pythonw.exe` via `Launch_JARVIS.bat` / `toggle_jarvis.vbs`) crashing on `input()`/`print()` when `sys.stdin`/`sys.stdout` are `None`, and added HUD startup readiness sync and accurate `SPEAKING`/`IDLE` state order.
- Fixed `Start_JARVIS.bat` quoting bug when falling back to `py -3`, added `Launch_JARVIS.bat` and `toggle_jarvis.vbs` fallbacks, and fixed PowerShell `1..0` mute volume bug (`skills/system_skill.py`) and hidden console launch flags (`core/desktop_automation.py`).
- Fixed `core/reflex.py` intent ordering (`start timer for 5 min` before `open_app`) and word boundaries (no false hits on `"happy"`, `"commute time"`, `"permute"`, `"unmute"`, `"today I..."`), plus Hinglish timer/RAG phrases and known user folder resolution (`downloads`, `desktop`, `documents`) in `skills/files_skill.py`.
- Fixed OpenAI `/v1/responses` nested output extraction in `core/llm_clients.py` (including Vision fallback and usage tracking).
- Fixed cross-platform `edge-tts` playback and interruptible `stop_speaking()` in `core/voice.py`.
- Wired `context` forwarding through `MultiAgentSwarm` / `OperatorAgent`, `env` dict support in `core/mcp_bridge.py`, retry failure feedback + atomic writes in `core/self_healing.py`, live stderr teeing + module auto-install in `core/supervisor.py`, strict traversal/`Content-Length`/query-string handling in `core/device_bridge.py` & `core/dashboard.py`, SQLite connection closing in `core/memory.py` & `core/cache.py`, and missing `import urllib.error` in tests.
- Added full regression suite in `tests/test_v3_regressions.py`.
