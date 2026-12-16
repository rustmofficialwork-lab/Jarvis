# JARVIS Desktop

A Windows desktop voice assistant using a local Qwen2.5 1.5B model, Whisper speech recognition, and Kokoro text-to-speech.

## Setup

1. Install **64-bit Python 3.11**.
2. Connect to the internet for the first setup so dependencies and model files can be installed.
3. Run `Start_Jarvis.bat`.
4. After setup, JARVIS runs its language model and speech components locally.

The launcher creates the `.venv` environment, installs the pinned dependencies, downloads missing model assets into `models/`, and starts the assistant.

## Updating

Use JARVIS's built-in update check or pull the latest `main` branch from this repository.

## Notes

- Windows desktop only.
- First-time setup requires internet access and several gigabytes of free disk space for model files and Python dependencies.
- The repository stores model assets separately from the application source; model files are downloaded by the setup script when missing.
