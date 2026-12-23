# JARVIS Desktop

Windows desktop voice assistant using a local Qwen2.5 0.5B Instruct model, Whisper speech recognition, and Kokoro text-to-speech.

## Install on Windows

1. Download and run **JARVIS-Setup.exe** from the latest successful GitHub Actions workflow artifact.
2. Complete the setup wizard. A Start Menu shortcut is created; a desktop shortcut is optional.
3. Launch JARVIS. The launcher checks for 64-bit Python 3.11 and attempts to install it for the current Windows user with Windows Package Manager (winget) if missing.
4. On first launch, JARVIS creates its Python environment, installs dependencies, and downloads required model assets. Internet access is required for first-time setup. The Qwen2.5 0.5B model is about 491 MB; speech-recognition and text-to-speech assets require additional disk space.

If automatic Python installation is unavailable, install Python 3.11 from the official Python website and launch JARVIS again.

## Uninstall and user data

Use **Settings > Apps > Installed apps > JARVIS > Uninstall**. The installer does not bundle AI models. User-created configuration, logs, and downloaded model data are not explicitly deleted by the installer.

## Developer build

The Windows installer is built by `.github/workflows/package.yml` using Inno Setup. Run the workflow manually from the repository's Actions tab or push a change to `main`. The resulting `.exe` is uploaded as a 30-day workflow artifact.

## Notes

- Windows x64 only.
- First launch requires internet access. Allow space for the ~491 MB local language model and additional speech-recognition and text-to-speech assets.
- The local Qwen2.5 0.5B GGUF model (~491 MB) and required speech assets are downloaded by `ensure_models.py` on first launch. After the new 0.5B file passes validation, the setup script removes only the previous JARVIS-managed Qwen2.5 1.5B files; unrelated user model files are left untouched.

## Optional external computer-use engine

JARVIS includes its own computer-automation adapter (`desktop_automation_adapter.py`). When enabled, it can hand an explicitly requested task to the third-party [Freefall Windows engine](https://github.com/walidboulanouar/freefall). The JARVIS Setup installer offers an **unchecked optional component** for the external engine (Freefall v0.3.0); the packaging workflow verifies the MSI SHA-256 before embedding it. If you skip that option, install the upstream **Freefall-windows-x64.msi** from the [official release](https://github.com/walidboulanouar/freefall/releases/tag/v0.3.0) and verify it against that release's `SHA256SUMS`. Freefall installs under Program Files and adds `freefall-windows` to PATH; JARVIS also checks the standard install path in case its current process has an older PATH. Configure a supported model/provider in the external engine before using it. The Windows preview MSI is unsigned; Windows security policy may block it. Do not disable Windows security to make it run.

**Attribution:** The adapter, command routing, installer integration, and tests are JARVIS project code. The optional automation engine is the separate third-party Freefall project; its original name, release, and source are credited here. JARVIS does not claim ownership of that engine.

Voice examples:

- `Use computer automation to inspect the current page` — starts a **dry-run** session (plans only; no input is injected).
- `Computer automation guide explain this error` — starts **read-only Guide** mode; it can explain and point, but never click or type.
- `Computer automation guide in Chrome to explain this page` — Guide mode scoped to Chrome.
- `Computer automation in Chrome to find the account settings page` — starts a **private Background** session scoped to Chrome.

The external engine opens in a separate visible console. Review its data-sharing notice and approve it there; JARVIS never auto-accepts consent. The Windows client is preview software. Drive mode is not enabled by this integration, and JARVIS does not report a task as complete: check the engine's own console for the result. Existing JARVIS OCR and automation remain available and unchanged.



## JARVIS Advanced (renamed Java source)

The complete Java 21 assistant supplied as the ORION source has been added as `advanced/JarvisBrain.java`, with its class, HUD labels, tray labels, memory/workspace folders, temporary paths, and `ORION_*` environment variables renamed to JARVIS equivalents. The Java source is preserved as a separate advanced runtime so it does not overwrite the existing Python JARVIS brain or replace its current HUD.

- Build: `powershell -ExecutionPolicy Bypass -File advanced\build.ps1`
- Run: `Run_Advanced_JARVIS.bat`
- The optional Java runtime needs Microsoft OpenJDK 21. The launcher attempts a per-user winget install if Java 21 is missing.
- This is a separate Java HUD/runtime, not yet the default Python launcher. Do not run both HUDs at the same time.


## JARVIS Unified Advanced (additional complete Java source)

The second supplied Java assistant source is included as `advanced/JarvisUnifiedBrain.java`. Its original ORION naming is changed to JARVIS, including the class, UI/tray labels, environment-variable prefixes, helper class names, temporary paths, and persistent storage names. The original feature structure is retained; two incomplete generic declarations and a Swing initialization-order compile error were corrected so it builds on Java 21. Its memory, skills, workspace, audit, and evaluation files use separate `jarvis_unified_*` names to avoid colliding with the first Java runtime.

- Build both Java runtimes: `powershell -ExecutionPolicy Bypass -File advanced\build.ps1`
- Launch this source: `Run_Unified_JARVIS.bat`
- Start Menu shortcut: **JARVIS Unified Advanced**
- It is a separate Java runtime/HUD, not merged into the default Python HUD or the first Java runtime. Do not launch multiple JARVIS HUDs simultaneously.
