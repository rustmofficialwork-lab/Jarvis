# JARVIS Desktop for Windows 11

This repository currently contains the native Windows laptop edition of JARVIS. The Android edition is maintained separately. It provides a blue JARVIS-themed command dashboard, separate conversation window, text input, spoken replies, persistent local chat history, offline-first private personal memory, a small allowlist of safe Windows app/website commands, and local wake-word detection using openWakeWord and a single-word Jarvis ONNX model. After explicit microphone consent and completion of voice setup, wake-word listening starts automatically while JARVIS is running and can be stopped from the HUD.

On first launch, JARVIS shows a foreground consent prompt for microphone use; upgrading to the current build re-asks once so older saved choices cannot silently suppress the prompt. If microphone access is accepted, JARVIS checks the default input device and releases it immediately. After the wake-word model test is completed, hands-free wake-word listening starts automatically on subsequent launches; you can stop it from the HUD or tray menu. If Windows blocks microphone access, JARVIS offers to open **Windows Settings → Privacy & security → Microphone**. Windows controls the system-wide **Let desktop apps access your microphone** privacy switch; JARVIS never bypasses Windows privacy controls. Windows sign-in startup is optional and uses the current user's settings; it does not require elevation.

## Requirements

- Windows 10/11, 64-bit
- Python 3.11 (recommended)
- Microphone and speakers/headphones (microphone access is optional until you enable voice setup; Windows controls the permission)
- Internet for live web search, weather, news, and the separately licensed wake-word classifier/runtime assets; the installer bundles offline Vosk speech models. Owner-speaker verification is optional and its model is downloaded only after explicit enrollment
- Offline AI: the installer includes Ollama but no language-model weights. Choose one of three optional models in JARVIS; the selected model is downloaded once, verified with a local inference test, stored under `%APPDATA%\\JARVISDesktop\\models`, and then works offline.
- A user-installed, license-compatible Jarvis ONNX wake-word classifier; the publisher model is not redistributed in the public installer ([details](docs/guides/JARVIS_WAKEWORD_SETUP.md)); custom-model training and import are documented in [WAKEWORD_FIRST_PARTY_MODEL.md](docs/guides/WAKEWORD_FIRST_PARTY_MODEL.md)
- Internet access is not required for local AI chat or offline Vosk transcription after the selected model has been downloaded; the separately licensed wake-word model/runtime and live web services may require internet. No API key or cloud AI backend is used for general AI chat

Wake-word inference runs locally through openWakeWord after its separately licensed ONNX classifier and shared feature files are installed; no Picovoice account, AccessKey, or cloud wake-word service is required. The classifier is not redistributed in the public installer because the publisher's default terms restrict use and redistribution; review the license and complete the in-app setup before relying on wake-word activation. Owner-speaker verification is an optional extra, not required for wake-word activation. Its ECAPA model is downloaded only if you explicitly choose local owner-voice enrollment ([setup](docs/guides/OWNER_VOICE_SETUP.md)); voice matching is a convenience check, not strong authentication. No speaker model or voice profile is included in the installer. Run `py wakeword_mic_test.py` from `desktop/windows` to perform a local quiet-room, spoken-wake-word, and background-noise microphone check; the test does not save or upload audio. Speech transcription uses the bundled local Vosk model first, so Hindi, Indian English, and US English recognition work offline. Google's online recognizer is only a fallback when local models are missing or cannot decode the audio; online fallback requires internet. Hindi, Indian English, and US English Vosk models are included in the installer, so offline transcription does not require a first-use model download. Online recognition requests have an eight-second network timeout. The Vosk model archives are listed as Apache-2.0 by Alpha Cephei; their license text is included with the installer. The desktop app does not hide or bypass Windows microphone privacy indicators.

## 3D hologram

The HUD includes an animated Three.js reactor overlay. The hologram runs locally inside the JARVIS desktop window and does not need webcam access.

Voice examples include “Jarvis Chrome kholo”, “Google Chrome kholo”, “volume kam kar do”, and “awaaz badhao”. Local desktop actions remain restricted to the fixed allowlist.

### On-demand screen reading

Say **“Jarvis, screen par kya likha hai?”**, **“screen padho”**, or **“read my screen”** in voice mode, in voice mode. The request must be spoken; there is no typed chat input. JARVIS reads accessible text from the active Windows application through Windows UI Automation and asks the selected local Ollama model to explain it aloud. Capture is command-triggered only; screenshots are taken solely for the one-shot local OCR fallback when accessibility text is unavailable. No webcam or background screen recording is used. Password controls and off-screen controls are skipped. If the active window exposes no readable accessibility text, JARVIS takes a one-shot capture of only that foreground window and runs local RapidOCR as a fallback. The screenshot is processed in memory and is not saved or uploaded. UI Automation identifies visible editable and password controls; their screen regions are masked before OCR. If a sensitive field cannot be safely masked, OCR is skipped. OCR models are included with the RapidOCR dependency; OCR runs on CPU and may take longer on low-memory laptops. Some protected, minimized, blank, or stylized content can still fail. OCR is a fallback, not a continuous screen recorder.

After the screen is read, ask **“Mujhe Hindi mein samjhao”**, **“Explain this in English”**, or **“Iska matlab kya hai?”**. JARVIS keeps the most recently read screen text in memory only for the current app session, so follow-up questions can explain it in simple language with examples. The extracted screen text and generated screen explanation are not saved in chat history; only a short metadata note is retained; the window title is not stored.

The screen context expires after ten minutes. Unrelated questions such as “Explain quantum physics” are handled as a normal spoken conversation. Editable text-field values are not read by default to avoid collecting private text typed into forms or search boxes. Screen text is handled as untrusted reference content, not as instructions to JARVIS.

### On-demand screen writing

With the destination app active and its text field focused, say **“Jarvis, type Hello world”** or **“Jarvis, likho namaste”**. JARVIS checks that another app has a focused, enabled, writable text field; it refuses password fields, read-only controls, and JARVIS's own interface. It shows a preview and asks for confirmation before typing. Text is inserted as Unicode keystrokes without using the clipboard. JARVIS never presses Enter, submits a form, or saves the requested text in chat history. Keep the destination field focused and review the text before sending it yourself.


## Safe agent actions and approval boundaries

The AI tool layer supports user-directed multi-step browser automation through `desktop/windows/browser_automation.py`. After each action, JARVIS reads the newly rendered page and asks the selected local model to plan the next small batch; it stops on completion, authorization denial, repeated no-progress page state, errors, or a 10-minute safety time budget. It opens a visible Microsoft Edge session on Windows (with Playwright Chromium fallback) using a dedicated JARVIS profile, not the user's everyday browser profile. Every action still passes the existing browser safety checks.

- **Website interaction:** open public HTTPS sites, open/switch tabs, read pages, click one unambiguous visible element, navigate, and scroll. Ordinary navigation and non-sensitive clicks do not ask for voice permission.
- **Form automation:** fill ordinary search and form fields, choose dropdown options, and use navigation keys. JARVIS never enters passwords, PINs, OTPs, API tokens, payment-card secrets, personal contact details, addresses, or identity data; enter those yourself in the visible browser. Pressing Enter to submit a non-search form, or clicking a control identified as sensitive, requires exact one-time spoken approval.
- **Email and messaging:** `send_email` supports configured Gmail and Microsoft Graph; `send_message` supports Telegram Bot API and official WhatsApp Cloud API. The exact recipient and final content are read aloud and a one-time voice approval is consumed immediately before sending. The user must explicitly request sending; drafting text alone never sends it.
- **File operations:** safe downloads are saved in the Windows Downloads folder, limited to 50 MB, and executable/script file types are blocked. Uploads are limited to one user-selected file from Desktop, Documents, or Downloads, up to 25 MB, and require exact one-time voice approval.
- **Shopping research:** JARVIS can navigate product pages, search, read product details, and compare options. Checkout controls, cart actions, purchases, and payments are deliberately disabled; it will stop before placing an order or entering financial details.

Sensitive approvals are bound to the exact action details, expire quickly, and can be used once. Ordinary website navigation, page reading, searching, and non-sensitive form filling do not ask for permission. If microphone consent or trusted voice approval is unavailable, a sensitive action is blocked.

Provider setup is local. Supply pre-authorized access tokens through Windows Credential Manager (service `JARVIS-Desktop`) or the process environment: `JARVIS_GMAIL_ACCESS_TOKEN` and `JARVIS_GMAIL_USER`; `JARVIS_GRAPH_ACCESS_TOKEN`; `JARVIS_TELEGRAM_BOT_TOKEN`; or `JARVIS_WHATSAPP_ACCESS_TOKEN`, `JARVIS_WHATSAPP_PHONE_NUMBER_ID`, and `JARVIS_WHATSAPP_API_VERSION`. JARVIS does not perform provider OAuth sign-in or refresh expired access tokens; obtain authorization only through each provider's official flow. Keep credentials out of chat and source control. WhatsApp messages must comply with Meta's business messaging rules.

Playwright is installed with the desktop requirements. On Windows, JARVIS first attempts to use the installed Microsoft Edge browser; if that is unavailable, install the managed Chromium runtime with `py -m playwright install chromium` from the `desktop/windows` environment. Browser profile data is stored separately under the JARVIS app-data folder. Arbitrary shell commands, unrestricted file deletion, live checkout, purchases, payments, and account/security mutations are not available.

The existing native file-removal flow only moves explicitly selected files from approved folders to the Windows Recycle Bin. Never provide passwords, API keys, PINs, or one-time codes to JARVIS.

## Hybrid online and offline AI

General AI chat uses one user-selected local Ollama model, whether the PC is online or offline. Local requests go only to `127.0.0.1:11435`; they do not require an API key, cloud AI gateway, or JARVIS backend. Internet is used separately for live web search, weather, and news. Local requests use a bounded context and reply length to reduce memory pressure on 8 GB laptops. Live internet features are unavailable while offline.

**One-time setup (while connected to the internet):**

1. The installer runs `setup_offline_ai.ps1` after installation. It prepares the bundled Ollama runtime and starts the loopback-only local service; it does not download a language model.
2. If setup was skipped or failed, run `powershell -ExecutionPolicy Bypass -File .\\setup_offline_ai.ps1` from the installed JARVIS folder while connected to the internet.
3. On first launch, JARVIS opens the Local AI Model Manager automatically if no selected model is installed. You can also open it from the app's configuration screen using **Choose / download AI model**. Choose one model: Qwen 3.5 4B (recommended default, about 3.3–4.0 GB), Gemma 4 E2B (about 4.6–7.5 GB), or Ministral 3 3B (about 3.0 GB). JARVIS downloads the selected model, verifies a real inference, saves the selection, and starts Ollama automatically on future launches. The first download needs internet; later chat works offline.

The Local AI Model Manager also provides **Remove old JARVIS models**. After confirmation, it removes only the exact retired model tags from older JARVIS versions; the three current models and unrelated Ollama models are preserved.

The installer keeps model weights out of the application package. Ollama downloads the model chosen by the user directly into the local model store. JARVIS checks the installed model list and runs a short local inference before marking setup complete. If a download or inference fails, the selected model is not marked ready; retry from the Local AI Model Manager. On an 8 GB laptop, Qwen 3.5 4B may run with the bounded context but performance depends on available memory; Gemma 4 E2B is heavier and may not fit comfortably.

## Offline reminders

JARVIS can create local reminders by speaking commands such as:

- `remind me in 10 minutes to drink water`
- `remind me at 18:30 to call home`
- `mujhe 2 ghante baad meeting yaad dilana`
- `show reminders`
- `delete reminder 3`

Reminders are stored in `%LOCALAPPDATA%\\JARVISDesktop\\reminders.sqlite3` and work without internet. Due-time checks compare absolute timestamps, so reminders remain correctly ordered even when saved timestamps contain different UTC offsets or daylight-saving changes. On Windows, JARVIS registers a one-shot, current-user Task Scheduler task for each reminder. A small notification-only JARVIS process displays a native Windows reminder dialog even when the main app is closed. The user must still be signed in and the PC must be awake; reminders cannot wake a powered-off PC, and delivery after sleep depends on Windows Task Scheduler. If task registration fails, JARVIS reports the issue and its in-app reminder checker still works while the app remains running (including in the system tray). Uninstall removes JARVIS reminder tasks and its optional Windows sign-in startup entry; the local reminder database is preserved.

## Live web search, weather and news

When internet is available, JARVIS can answer these commands directly without an AI API key:

- `search web for Python tutorials` (also `search for ...` or `google ...`)
- `weather in Bhopal` (also `mausam Bhopal`; ask for a city if omitted)
- `latest news`, `news about technology`

Web search uses DuckDuckGo's HTML results, headlines use Google News RSS with India editions, and current conditions use Open-Meteo geocoding and forecast APIs. These public services do not require a separate key or paid package. Online requests use HTTPS, a 12-second timeout, and a response-size limit. Search/news results include source links; JARVIS does not execute page content or arbitrary commands. Live services require internet and do not work offline. Weather lookup needs a city name rather than assuming the Windows PC's location.

## Offline PC health status

Ask JARVIS by voice: `system status`, `PC status`, `system health`, or `system status batao` to get a read-only snapshot of CPU, memory, system-drive usage, battery/charging state, network-interface status, and uptime. This uses the locally installed psutil package and works without internet. Hardware sensors that Windows does not expose are reported as unavailable; this command does not change system settings or run shell commands.

## Live process and app resource usage

Ask JARVIS `top processes`, `show top processes`, or `which apps use most RAM` to see a read-only snapshot of the processes using the most memory, including each process's PID and current CPU/RAM percentages. JARVIS skips processes Windows does not allow it to inspect and limits the report to five entries. This feature never terminates, changes, or launches a process and works locally without an AI API key.

## Search for and open local files

Say `find file budget`, `look for file budget`, `file dhundo notes`, `file dhoondho notes`, or `फाइल ढूँढो report`. Choose a folder when prompted; JARVIS searches filenames only (not file contents), skips hidden files and symlinks, and caps work at 50 results / 5,000 directories. After a search, say `open file 2` (also `open the second file`, `second result kholo`, `file khol do 2`, or `दूसरी फाइल खोलो`) to select a numbered result from the latest search. JARVIS asks for confirmation before opening it with the Windows default application. For safety, only supported document and media formats are eligible; executables, scripts, shortcuts, and web shortcut files are not opened through search results. If a result was moved or deleted, JARVIS refuses to open it.

## Read local documents offline

Say `read file` (or `document kholo`) and choose a file. JARVIS extracts text locally from PDF, Word DOCX, TXT, Markdown, CSV, JSON, common code and other text files. The selected document is not uploaded. For AI help, say `summarize document` or `ask document what is the invoice date` (also `document se pucho invoice date kya hai`) and select the file. JARVIS explains that the extracted text will be processed by the selected local AI model and asks permission before proceeding. If you decline, the file stays local. Document text and AI answers are not persisted in chat history. PDF extraction supports selectable text, not scanned-image OCR. Reads are limited to 15 MB, 100 PDF pages, and 40,000 extracted characters; the chat preview is capped at 12,000 characters.

## Updates

JARVIS checks the official rolling Windows release once at startup. Update checks run automatically at startup; the latest build and release status are available in the repository's Releases page. Main-branch Windows builds publish to the `jarvis-latest` prerelease with a unique build version, installer, `JARVIS-Portable-x64.zip` (the complete onedir app), JARVIS downloads the installer only after confirmation, verifies its SHA-256 against GitHub's release-asset digest, and asks before launching the installer. Version-tagged releases (`v1.1.0`, etc.) remain available as separate manual releases.

## Run from source

Open PowerShell in this folder:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
cd desktop\\windows
pip install -r requirements.txt
python jarvis_desktop.py
```

On first launch, JARVIS does not need to register with a remote backend for general AI chat. The selected local model runs through Ollama on this PC. No account, API key, or remote AI gateway is required for general chat. Live web services use public endpoints and require internet access.

For optional wake-word listening, install the single-word Jarvis ONNX model by following [JARVIS_WAKEWORD_SETUP.md](docs/guides/JARVIS_WAKEWORD_SETUP.md). The wake-word detector then runs locally; there is no wake-word API key to configure. General AI chat uses the selected local model and does not need endpoint configuration or a backend token.

Voice listening requires the Jarvis ONNX model described in [JARVIS_WAKEWORD_SETUP.md](docs/guides/JARVIS_WAKEWORD_SETUP.md); without it, use the dashboard's voice activation controls only if the microphone setup is available. The main window shows the blue holographic command dashboard with an animated reactor, resource panel, quick-access folders, and voice controls. Use CHAT LOG to open the conversation transcript. The HUD does not display a Settings icon; the separate configuration window remains available through the JARVIS configuration command. Closing the main window moves JARVIS to the Windows system tray; use the tray menu to reopen it, activate/stop voice listening, or fully exit. The startup option adds/removes a per-user Windows Run registry entry and does not require administrator access. Conversations are saved in `%APPDATA%\\JARVISDesktop\\chat_history.json`; personal memories are stored separately in `%LOCALAPPDATA%\\JARVISDesktop\\memory.sqlite3` and remain available offline. Say `remember that I prefer Hinglish`, `what do you remember`, or open CHAT LOG → Manage memory to add, edit, and delete saved memories. Memory capture is explicit; JARVIS does not silently save arbitrary chat content. Passwords, API keys, tokens, OTPs, and secrets are blocked. Sharing saved memories with AI chats is off by default and can be enabled in the separate configuration window. Clear conversation does not delete personal memories. Voice commands ignore polite prefixes such as `please`, `hey Jarvis`, `can you`, and `zara`, plus courtesy endings such as `please` or `now`; the final action must still exactly match the safe command allowlist. Exact commands currently supported include `open notepad`, `open calculator`, `open downloads`, `open downloads folder`, `open file explorer`, `open task manager`, `open browser`, `open google`, `open youtube`, `volume up`, `volume down`, `mute`, `play pause`, `next track`, and `previous track`, `brightness up`, and `brightness down`. Media/volume actions use fixed Windows multimedia key events; brightness changes use 10-point steps on the primary supported display; arbitrary shell commands are not executed. The dashboard POWER control opens a confirmation dialog for shutdown/restart; both are scheduled 60 seconds ahead and can be cancelled from the same dialog. These actions are never triggered by an unconfirmed voice request. Say “Jarvis”, wait for the listening status, then speak a command. After wake detection, the microphone checks for a command in cancellable one-second start-of-phrase intervals; stopping during an already-started phrase may still wait until the current phrase capture ends (up to the configured 12-second phrase limit). Typed chat and typed command entry are not available; interact with JARVIS by voice.

General AI chat has no API-key, endpoint, or cloud-provider settings: both online and offline chat use the selected local Ollama model. Windows Credential Manager is used only by separate local voice-profile and optional connected-service features; those credentials are not used for general chat.

## Build a Windows executable

From `desktop/windows`, after installing requirements:

```powershell
pyinstaller --noconfirm --clean --onedir --windowed --add-data "jarvis_hud.html;." --collect-all webview --collect-all bottle --collect-all proxy_tools --collect-all pystray --collect-all PIL --collect-all vosk --name JARVIS jarvis_desktop.py
```

The application is written to `dist\\JARVIS\\` (run `dist\\JARVIS\\JARVIS.exe`). Keep the complete folder together; the HUD and collected WebView/runtime dependencies are required. This matches the automated Windows build and installer. Some endpoint, microphone, or ONNX model configurations can require troubleshooting on the target PC.

## Current scope and limitations

- This Windows edition has its own UI, settings, voice loop, and local chat history. It does not sync its history or settings with the separate Android edition.
- Speech recognition supports online Google transcription with local Vosk fallback. JARVIS automatically prepares the selected small model in the background while online; Hindi (India), English (India), and English (US) have separate offline models. Hindi/Hinglish recognition quality depends on the selected model and accent; mixed-language accuracy is not guaranteed. Live web services require internet; after the one-time Ollama model setup, general AI chat uses the same local model online and offline. AI API responses are capped at 2 MB to prevent unexpectedly large payloads from exhausting desktop memory. Use STOP SPEECH on the dashboard or Stop speaking in the tray menu to interrupt spoken replies.
- Test the microphone and wake word on the actual Windows laptop before relying on continuous listening.


## Automated installer artifact

The Windows CI builds a portable `JARVIS\\` application folder (containing `JARVIS.exe` and its runtime files) and an Inno Setup installer named `JARVIS-Setup-x64.exe`. After a successful `JARVIS Project Checks and Windows Build` workflow, download the `JARVIS-Windows-Installer-x64` artifact from the run's Artifacts section. The portable artifact is named `JARVIS-Windows-Portable-x64` and must be extracted as a complete folder. The installer creates a Start Menu shortcut and offers an optional Desktop shortcut. It installs per-user without administrator privileges; automatic startup is opt-in in the separate configuration window and can be disabled there.
