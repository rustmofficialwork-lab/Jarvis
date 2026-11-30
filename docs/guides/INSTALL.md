# JARVIS: download karo aur use karo

Windows installer GitHub Actions automatically banata hai. App install karne ke liye source ZIP ko repository mein upload karne ya code compile karne ki zaroorat nahi hai.

## Installer download karo

1. Repository ka **Actions** tab kholo: https://github.com/rustmofficialwork-lab/Jarvis/actions
2. Sabse naya **JARVIS Project Checks and Windows Build** run kholo.
3. Run ke **completed** hone aur green **Success** result aane ka wait karo. Installer build fail ya in-progress ho to download ko ready mat samjho.
4. **Artifacts** section se `JARVIS-Setup` download karo. ZIP mein `JARVIS-Setup-x64.exe` aur SHA-256 file hoti hai.
5. Agar aapne `main` branch mein code change push kiya hai, to us push ke baad bana hua latest run hi check karo. Zaroorat par Actions workflow ke **Run workflow** option se build manually start kiya ja sakta hai.

## Install

1. Downloaded `JARVIS-Setup.zip` extract karo. `JARVIS-Setup-x64.exe` run karo.
2. Installer mein Ollama runtime hota hai, AI model weights nahi. First launch par JARVIS Local AI Model Manager automatically kholta hai. Wahan Qwen 3.5 4B (recommended default), Gemma 4 E2B, ya Ministral 3 3B select karo. JARVIS selected model ko download karega, local inference se verify karega, aur selection save karega. Approximate downloads: Qwen 3.5 4B 3.3–4.0 GB, Gemma 4 E2B 4.6–7.5 GB, Ministral 3 3B 3.0 GB. Pehle download ke liye internet chahiye; baad mein selected model offline chalega.
3. App abhi code-signed nahi hai, isliye Windows SmartScreen warning dikha sakta hai. Publisher verify kiye bina kisi unexpected installer ko run mat karo.
4. Model download aur inference verification complete hone ke baad JARVIS chat use kar sakte ho. Try: `good morning jarvis`, `notepad kholo aur phir calculator kholo`, `brain check`.

## Voice setup

Voice ke liye app ke andar **Set up wake word** aur **owner voice** ka guided setup follow karo. Wake-word model ko license ke kaaran installer mein bundle nahi kiya gaya hai; setup ke waqt publisher ki license terms review karo. Owner voice profile aapki apni awaaz se locally enroll hoti hai.
