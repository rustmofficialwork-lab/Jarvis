# JARVIS Desktop

Windows desktop voice assistant using a local Qwen2.5 1.5B model, Whisper speech recognition, and Kokoro text-to-speech.

## Install on Windows

1. Download and run **JARVIS-Setup.exe** from the latest successful GitHub Actions workflow artifact.
2. Complete the setup wizard. A Start Menu shortcut is created; a desktop shortcut is optional.
3. Launch JARVIS. The launcher checks for 64-bit Python 3.11 and attempts to install it for the current Windows user with Windows Package Manager (winget) if missing.
4. On first launch, JARVIS creates its Python environment, installs dependencies, and downloads required model assets. Internet access and several gigabytes of free disk space are required.

If automatic Python installation is unavailable, install Python 3.11 from the official Python website and launch JARVIS again.

## Uninstall and user data

Use **Settings > Apps > Installed apps > JARVIS > Uninstall**. The installer does not bundle AI models. User-created configuration, logs, and downloaded model data are not explicitly deleted by the installer.

## Developer build

The Windows installer is built by `.github/workflows/package.yml` using Inno Setup. Run the workflow manually from the repository's Actions tab or push a change to `main`. The resulting `.exe` is uploaded as a 30-day workflow artifact.

## Notes

- Windows x64 only.
- First launch requires internet access and several gigabytes of free disk space.
- Large AI model files are downloaded by the existing `ensure_models.py` on first launch.

## Optional external computer-use engine

JARVIS includes its own small computer-automation adapter (`desktop_automation_adapter.py`) and can hand an explicitly requested task to the third-party [Freefall Windows client](https://github.com/walidboulanouar/freefall). The JARVIS Setup installer now offers an **unchecked optional component** to install the official Freefall v0.3.0 Windows MSI; the packaging workflow verifies the MSI SHA-256 before embedding it. If you skip that option, install **Freefall-windows-x64.msi** from the [official release](https://github.com/walidboulanouar/freefall/releases/tag/v0.3.0) and verify it against that release's `SHA256SUMS`. Freefall installs under Program Files and adds `freefall-windows` to PATH; JARVIS also checks the standard install path in case its current process has an older PATH. Configure a supported model/provider in Freefall before using it. The Windows preview MSI is unsigned; Windows security policy may block it. Do not disable Windows security to make it run.

The adapter and its tests are JARVIS-authored integration code; the separately installed automation engine remains the third-party Freefall project and is credited above.

Voice examples:

- `Use Freefall to inspect the current page` — starts a **dry-run** session (plans only; no input is injected).
- `Freefall guide explain this error` — starts **read-only Guide** mode; it can explain and point, but never click or type.
- `Freefall guide in Chrome to explain this page` — Guide mode scoped to Chrome.
- `Freefall in Chrome to find the account settings page` — starts a **private Background** session scoped to Chrome.

Freefall opens in a separate visible console. Review its data-sharing notice and approve it there; JARVIS never auto-accepts consent. The Windows client is preview software. Drive mode is not enabled by this integration, and JARVIS does not report a task as complete: check Freefall's own console for the result. Existing JARVIS OCR and automation remain available and unchanged.
