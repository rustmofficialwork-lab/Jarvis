# JARVIS v4 — Self-Healing, Multi-Agent Voice Assistant

A clean, modular, zero-crash AI assistant that runs **out of the box** (even offline with zero API keys!) and scales up seamlessly with Gemini, Groq, OpenAI, or local Ollama, optional voice, screen vision, MCP servers, and autonomous project building.

## Quick Start (Zero-Touch)

- **Windows**: Double-click `Start_JARVIS.bat` (auto-checks Python 3.10+, creates `.venv`, runs `bootstrap.py`, launches `core.supervisor`).
- **Silent HUD Launch (Windows)**: Double-click `Launch_JARVIS.bat` or `toggle_jarvis.vbs`.
- **macOS / Linux**: Run `./start.sh`.
- **Single command / smoke test**:
  ```bash
  python main.py --self-test
  python main.py --headless -c "time kya hua"
  python main.py --headless -c "build a neon game"
  ```

## Optional Full Voice/Vision/Browser Install

Core JARVIS runs on pure Python stdlib fallbacks so first launch never breaks on missing compilers or offline setups. Install extras anytime:
```bash
pip install -r requirements-optional.txt
```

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
- `mcp tools` — tools allowed for the Brain agent.
- `/mcp call server::tool {"key":"value"}` — explicitly call an allow-listed tool.
- Add `--confirm` only after reviewing arguments for a tool listed in `require_confirmation_tools`.

When enabled, the Brain can select an allow-listed MCP tool for a request. Tool arguments are schema-validated before execution. Tools listed in `require_confirmation_tools` are never auto-run by the Brain; they require an explicit CLI confirmation command.

## API Keys (Optional)

Edit `.env` (auto-created from `.env.example` on first run):
- `GEMINI_API_KEY` — default fast model `gemini-4-hydrogen`, deep model `gemini-4-carbon` (`google-genai` SDK v1 + REST fallback)
- `GROQ_API_KEY` — default fast model `openai/gpt-oss-20b`, deep model `openai/gpt-oss-120b`
- `OPENAI_API_KEY` — default fast model `gpt-6.1-terra`, deep model `gpt-6.2-sol`
- `OLLAMA_BASE_URL` — local zero-cost OpenAI-compatible server

## Architecture — 8 Core Pillars

1. **Voice & Floating HUD** (`core/voice.py`, `core/hud.py`): Wake word, multilingual STT, Edge-TTS/pyttsx3 with barge-in interrupt, lightweight voice biometrics/PIN gate, and glowing blue circular Tkinter HUD (`IDLE`, `LISTENING`, `THINKING`, `SPEAKING`).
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

## v4.0.1 Fixes
- Fixed silent windowless GUI launch (`pythonw.exe` via `Launch_JARVIS.bat` / `toggle_jarvis.vbs`) crashing on `input()`/`print()` when `sys.stdin`/`sys.stdout` are `None`, and added HUD startup readiness sync and accurate `SPEAKING`/`IDLE` state order.
- Fixed `Start_JARVIS.bat` quoting bug when falling back to `py -3`, added `Launch_JARVIS.bat` and `toggle_jarvis.vbs` fallbacks, and fixed PowerShell `1..0` mute volume bug (`skills/system_skill.py`) and hidden console launch flags (`core/desktop_automation.py`).
- Fixed `core/reflex.py` intent ordering (`start timer for 5 min` before `open_app`) and word boundaries (no false hits on `"happy"`, `"commute time"`, `"permute"`, `"unmute"`, `"today I..."`), plus Hinglish timer/RAG phrases and known user folder resolution (`downloads`, `desktop`, `documents`) in `skills/files_skill.py`.
- Fixed OpenAI `/v1/responses` nested output extraction in `core/llm_clients.py` (including Vision fallback and usage tracking).
- Fixed cross-platform `edge-tts` playback and interruptible `stop_speaking()` in `core/voice.py`.
- Wired `context` forwarding through `MultiAgentSwarm` / `OperatorAgent`, `env` dict support in `core/mcp_bridge.py`, retry failure feedback + atomic writes in `core/self_healing.py`, live stderr teeing + module auto-install in `core/supervisor.py`, strict traversal/`Content-Length`/query-string handling in `core/device_bridge.py` & `core/dashboard.py`, SQLite connection closing in `core/memory.py` & `core/cache.py`, and missing `import urllib.error` in tests.
- Added full regression suite in `tests/test_v3_regressions.py`.
