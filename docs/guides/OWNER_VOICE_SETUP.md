# Local owner voice verification

## What JARVIS does

Owner-voice verification is **optional**, not a prerequisite for wake-word listening. The voice setup wizard offers an explicit **Enroll owner voice (local)** action. Only when the user chooses it, the wizard records eight prompted 3-second clips after microphone consent and explicit confirmation. The raw WAV clips are temporary and are deleted after the profile is created.

The Windows installer does not bundle the ECAPA-TDNN ONNX speaker-embedding model. If you explicitly choose enrollment, JARVIS downloads the pinned model once into the local app-data folder, verifies its SHA-256 checksum, and then uses it locally through ONNX Runtime. The default install and wake-word operation do not need this model. The derived voice embedding is stored in Windows Credential Manager through the existing keyring integration; raw recordings are not uploaded and are not retained by the enrollment flow.

At runtime, the wake listener first detects “Jarvis”. If an owner profile has been enrolled, JARVIS asks for a separate short phrase and compares a 3.2-second in-memory sample with that profile before opening command capture. If no profile exists, JARVIS skips this extra check and proceeds directly to command capture after the wake word. When verification is enabled, a non-match or short sample is rejected. The verification phrase is not saved.

## Setup

1. Open JARVIS Voice Setup and grant microphone permission.
2. Complete **Check microphone**.
3. (Optional) Select **Enroll owner voice (local)** only if you want an additional speaker check, and confirm that you are enrolling your own voice.
4. If you chose enrollment, read the prompts naturally while JARVIS records the eight samples.
5. Complete the wake-word test and finish setup. Enrollment is not required.

The normal desktop installation already installs NumPy and ONNX Runtime from `../../desktop/windows/requirements.txt`. If you are repairing an older installation, run from `desktop/windows`:

```powershell
py -m pip install -r voice_identity_requirements.txt
```

To reset the profile, run:

```powershell
py owner_voice_setup.py --reset --confirm
```

Re-enroll after changing the microphone substantially or if verification becomes unreliable.

## Privacy and security limits

- Voice samples and the derived profile are biometric information. Enroll only your own voice, keep Windows access protected, and delete the profile when no longer needed.
- Raw enrollment WAV clips are temporary; the derived embedding is stored in the OS credential vault.
- The ECAPA model is a general speaker-embedding model trained on VoxCeleb, not a model trained specifically on the owner. The initial cosine threshold is 0.25, a starting point rather than a threshold calibrated to every microphone or user. Evaluate it with separate owner and consented non-owner recordings before relying on the gate.
- Voice matching is not liveness detection. A recording, voice imitation, or other spoofing may pass. It is a convenience gate only and must never be used as the sole protection for payments, accounts, passwords, or other sensitive actions.
- A failed or uncertain comparison rejects activation. If the microphone or room changes, re-enroll and evaluate before relying on it.

Model reference: https://huggingface.co/kenrunio/transcriber-speaker-onnx (Apache-2.0 ONNX conversion of SpeechBrain ECAPA-TDNN). Model card documents 16 kHz mono input and 192-dimensional embeddings.
