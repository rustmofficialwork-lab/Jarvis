# Single-word "Jarvis" wake-word model

JARVIS prefers the custom-trained first-party ONNX classifier at `%APPDATA%\\JARVISDesktop\\wakewords\\jarvis_first_party.onnx`. The first-party model is valid only when both `jarvis_first_party.onnx` and `jarvis_first_party.onnx.data` are present and non-empty. If either first-party file exists but the pair is incomplete, JARVIS blocks wake-word detection and reports the missing file instead of silently falling back.

## One-time setup

1. Start JARVIS and grant microphone permission when prompted.
2. In the voice setup window, choose **Check microphone**.
3. **Preferred first-party model:** if you have the locally trained `jarvis_first_party.onnx` and its companion `jarvis_first_party.onnx.data`, keep both files in the same folder. In the voice setup window, click **Import first-party wake-word model** and select `jarvis_first_party.onnx`. JARVIS validates and installs the adjacent `.onnx.data` file as a pair. You can also use the command-line installer from `desktop/windows`:
   ```powershell
   py install_first_party_wakeword.py --model "C:\path\to\jarvis_first_party.onnx" --confirm
   ```
   The installer validates and copies both files into `%APPDATA%\JARVISDesktop\wakewords`. Do not separate, rename, or omit the `.onnx.data` file.
4. If you do not have the first-party pair, use **Set up publisher fallback** for the legacy publisher model. Review the publisher's license and follow its download instructions. The app validates the downloaded model before installing it.
5. Choose **Test wake word — say Jarvis** and say **"Jarvis"** clearly three times when prompted. The short test runs locally, saves no audio, and setup only finishes after all three detections register (the counter shows `1/3`, `2/3`, then `3/3`).
6. After setup is completed, JARVIS automatically starts local wake-word listening on the next launch (and immediately after the setup wizard), provided microphone consent is granted and a valid wake-word model is installed. Owner voice enrollment is optional; when a profile exists, it adds a speaker check after wake detection. See [OWNER_VOICE_SETUP.md](OWNER_VOICE_SETUP.md).

For the legacy publisher model, the expected filename is:

`Jarvis_20260313_215039.onnx`

Expected legacy installed path:

`%APPDATA%\JARVISDesktop\wakewords\Jarvis_20260313_215039.onnx`

For the first-party model, the installed files are:

`%APPDATA%\JARVISDesktop\wakewords\jarvis_first_party.onnx`

`%APPDATA%\JARVISDesktop\wakewords\jarvis_first_party.onnx.data`

The first-party model takes priority. If either file in that pair is missing or empty, JARVIS reports the incomplete pair and does not silently switch to the legacy model. The voice setup window now has a dedicated **Import first-party wake-word model** action; the publisher download is explicitly a separate fallback.

## Internet and offline behavior

Internet is needed for the publisher's one-time model download and for openWakeWord's shared feature/VAD runtime files on first activation. JARVIS stores these shared assets under `%APPDATA%\\JARVISDesktop\\wakeword_runtime\\models` so standard Windows users do not need write access to the installation folder. JARVIS requests these shared assets without downloading openWakeWord's unrelated pretrained wake-word model catalog. After those files are cached, wake-word detection runs locally on the PC and does not send microphone audio to a wake-word cloud service. Speech-to-text tries the bundled local Vosk models first (selected language, then Indian English/Hindi fallback). Online recognition is attempted only if local recognition cannot produce text and an internet connection is available.

The app does not silently fetch or redistribute the custom model because the publisher gates downloads behind its own page and its default model terms are personal/non-commercial. The user must complete the publisher's download step and review those terms.

## Microphone diagnostics

To list available Windows microphone/input devices:

```powershell
py wakeword_mic_test.py --list-devices
```

The list shows each input device's PyAudio index. To test a particular microphone, pass that index:

```powershell
py wakeword_mic_test.py --device-index 2
```

Replace `2` with the index shown for the microphone you want to test. If no index is supplied, the Windows/PyAudio default input is used.

The local diagnostic runs three short phases: quiet room, five spoken "Jarvis" attempts, and ordinary background noise. It reports peak confidence and activation counts. It does not save or upload audio. Repeat it with the microphone, distance, room and speaker volume you normally use. A spot-check is not a guarantee of zero false activations or perfect recall.

The live detector requires confidence above its model-specific threshold for two consecutive 80 ms audio frames, plus its existing two-second cooldown. Automatic listening starts only after the user completes the voice wizard, grants the current microphone-consent prompt, and installs a valid wake-word model. Owner voice enrollment is optional. A new consent prompt is shown because wake listening can now start automatically on app launch. The legacy publisher model retains 0.5; the first-party model currently uses 0.7 as a provisional candidate from its initial feature-array sweep, not as a microphone-calibrated production threshold. This filters isolated confidence spikes but does not replace real-room testing.

## Model and license

The model page reports 87.3% recall with background noise and room reverb, and 0.00 false activations/hour on its benchmark at threshold 0.5. These are publisher-reported benchmark figures, not a guarantee for every microphone or room. JARVIS' two-frame activation rule also differs from the publisher's benchmark procedure.

The model is offered for personal and non-commercial use by default. Review the model page's license terms before using it commercially. The model binary is not included in this repository; download it from the publisher.
