# First-Run Setup Guide (Windows, macOS, Linux)

## 1. Install & Launch

### Windows
- Run `Start_JARVIS.bat` (creates `.venv`, runs `bootstrap.py`, launches supervisor).
- For silent floating orb launch: run `Launch_JARVIS.bat` or `toggle_jarvis.vbs`.
- To build a Windows installer: run `scripts/build_windows.ps1` with Inno Setup (`installer/windows/jarvis_setup.iss`).

### Linux
```bash
chmod +x scripts/install_linux.sh start.sh
./scripts/install_linux.sh
./start.sh --gui
```
Optional system packages (Debian/Ubuntu) for GUI orb and offline voice:
```bash
sudo apt install python3-tk portaudio19-dev espeak-ng scrot
```

### macOS
```bash
chmod +x scripts/install_macos.sh start.sh
./scripts/install_macos.sh
./start.sh --gui
```
Optional Homebrew packages:
```bash
brew install portaudio python-tk
```
Grant Microphone permission in **System Settings → Privacy & Security → Microphone** before enabling continuous listening.

## 2. Optional Dependencies
Install voice, vision, credential vault, and automation extras inside `.venv`:
```bash
.venv/bin/pip install -r requirements-optional.txt   # Linux/macOS
.venv\Scripts\pip install -r requirements-optional.txt  # Windows
```

## 3. Configure Providers (Right-Click Orb → Settings)
- **Cloud APIs** (one eligible provider called per request, automatic fallback):
  - **Cerebras** (`CEREBRAS_API_KEY`)
  - **Groq** (`GROQ_API_KEY`)
  - **Gemini** (`GEMINI_API_KEY`)
  - **OpenRouter** (`OPENROUTER_API_KEY`)
  - **NVIDIA** (`NVIDIA_API_KEY`)
- **Pinned Local Model**: `Qwen 2.5 1.5B` via Ollama:
  ```bash
  ollama pull qwen2.5:1.5b
  ```
  Legacy `OLLAMA_MODEL` overrides are ignored by design.

## 4. Diagnostics & Self-Test
```bash
python3 main.py --self-test
python3 main.py --diagnostics
```
