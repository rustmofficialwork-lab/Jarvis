"""Premium futuristic tabbed Settings window for JARVIS v5.

Safely lazy-imports tkinter so headless Linux environments and CLI/test runs
never fail at import time. Uses Toplevel when a Tk root already exists (fixing
the double-Tk event-loop bug).
"""
from __future__ import annotations

import threading
from typing import Callable, Dict, Optional

from config import JarvisConfig, save_env_key
from core.backup import BackupManager
from core.platform_info import collect_platform_report


# Model providers and API-key testing are intentionally removed.
PROVIDERS: Dict[str, Dict[str, str]] = {}


def check_provider_connection(*args, **kwargs) -> tuple[bool, str]:
    return False, "Model providers have been removed."


class SettingsWindow:
    """Tabbed futuristic settings control center for APIs, Voice, Automation & Diagnostics."""

    BG = "#060e1a"
    CARD = "#0b1929"
    BORDER = "#173c57"
    FIELD = "#071422"
    FG = "#e6f7ff"
    MUTED = "#8da9c1"
    CYAN = "#00d9ff"
    GREEN = "#34d399"
    RED = "#fb7185"
    AMBER = "#fbbf24"

    def __init__(self, config: JarvisConfig, on_saved: Optional[Callable[[], None]] = None):
        import tkinter as tk
        from tkinter import messagebox, ttk

        self._tk = tk
        self._ttk = ttk
        self._messagebox = messagebox
        self.config = config
        self.on_saved = on_saved
        self.cred_store = SecureCredentialStore(config.base_dir)
        self.entries: Dict[str, tk.Entry] = {}
        self.model_entries: Dict[str, tk.Entry] = {}
        self.pro_model_entries: Dict[str, tk.Entry] = {}
        self.show_btns: Dict[str, tk.Button] = {}
        self.status_labels: Dict[str, tk.Label] = {}
        self.status_text: Dict[str, str] = {}
        self.vars: Dict[str, object] = {}

        # Avoid double tk.Tk() crash when invoked from FloatingHUD's Tk event loop
        existing_root = getattr(tk, "_default_root", None)
        if existing_root is not None:
            self._owns_root = False
            self.root = tk.Toplevel(existing_root)
        else:
            self._owns_root = True
            self.root = tk.Tk()

        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
        self.root.title("JARVIS  |  Control Center")
        self.root.geometry("980x780")
        self.root.minsize(820, 620)
        self.root.minsize(840, 680)
        self.root.configure(bg=self.BG)
        self.root.attributes("-topmost", True)
        self._build()
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        if self._owns_root:
            self.root.mainloop()

    def _build(self) -> None:
        tk, ttk = self._tk, self._ttk
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("J.TNotebook", background=self.BG, borderwidth=0)
        style.configure(
            "J.TNotebook.Tab",
            background="#0e2236", foreground=self.MUTED,
            padding=(18, 9), font=("Helvetica", 10, "bold"),
        )
        style.map(
            "J.TNotebook.Tab",
            background=[("selected", "#143854")],
            foreground=[("selected", self.CYAN)],
        )
        style.theme_use("clam")
        style.configure(
            "J.TButton",
            background="#0e2238",
            foreground="#38bdf8",
            bordercolor="#0ea5e9",
            lightcolor="#0e2238",
            darkcolor="#0e2238",
            focuscolor="#0e2238",
            borderwidth=1,
            relief="flat",
            font=("Segoe UI", 9, "bold"),
            padding=(12, 6),
        )
        style.map(
            "J.TButton",
            background=[("active", "#0369a1"), ("pressed", "#0284c7")],
            foreground=[("active", "#ffffff")],
        )

        outer = tk.Frame(self.root, bg=self.BG)
        outer.pack(fill="both", expand=True, padx=20, pady=14)

        header = tk.Frame(outer, bg=self.BG)
        header.pack(fill="x", pady=(0, 10))
        tk.Label(
            header, text="JARVIS CONTROL CENTER", bg=self.BG, fg=self.FG,
            font=("Segoe UI", 18, "bold"),
        ).pack(anchor="w")
        tk.Label(
            header,
            text=f"VOICE-FIRST ASSISTANT  •  v{self.config.version}  •  MODEL-FREE",
            bg=self.BG, fg=self.CYAN, font=("Helvetica", 9, "bold"),
        ).pack(anchor="w", pady=(4, 0))

        notebook = ttk.Notebook(outer, style="J.TNotebook")
        notebook.pack(fill="both", expand=True)

        tab_api = tk.Frame(notebook, bg=self.BG)
        tab_voice = tk.Frame(notebook, bg=self.BG)
        tab_auto = tk.Frame(notebook, bg=self.BG)
        tab_diag = tk.Frame(notebook, bg=self.BG)

        notebook.add(tab_api, text="Cloud APIs")
        notebook.add(tab_voice, text="Voice")
        notebook.add(tab_auto, text="Automation & Permissions")
        notebook.add(tab_diag, text="Diagnostics & Privacy")

        self._build_api_tab(tab_api)
        self._build_voice_tab(tab_voice)
        self._build_automation_tab(tab_auto)
        self._build_diagnostics_tab(tab_diag)

        footer = tk.Frame(outer, bg=self.BG)
        footer.pack(fill="x", pady=(14, 0))
        ttk.Button(footer, text="SAVE SETTINGS", style="J.TButton", command=self.save).pack(side="right")
        ttk.Button(footer, text="CLOSE", style="J.TButton", command=self.close).pack(side="right", padx=(0, 10))

    def _build_api_tab(self, parent) -> None:
        tk = self._tk
        frame = tk.Frame(parent, bg=self.CARD, highlightbackground=self.BORDER, highlightthickness=1, padx=24, pady=24)
        frame.pack(fill="both", expand=True, padx=10, pady=14)
        tk.Label(
            frame,
            text="AI MODEL INTEGRATION REMOVED",
            bg=self.CARD, fg=self.CYAN, font=("Helvetica", 13, "bold"),
        ).pack(anchor="w", pady=(4, 10))
        tk.Label(
            frame,
            text="No local model, cloud model, provider API key, or model endpoint is used by this build. Voice recognition, speech output, fixed commands, and automation remain separate.",
            bg=self.CARD, fg=self.FG, font=("Helvetica", 10), wraplength=620, justify="left",
        ).pack(anchor="w")

    def _provider_card(self, parent, provider: str, row: int, col: int) -> None:
        tk, ttk = self._tk, self._ttk
        meta = PROVIDERS[provider]
        card = tk.Frame(
            parent, bg=self.CARD, highlightbackground=self.BORDER,
            highlightthickness=1, padx=16, pady=14,
        )
        card.grid(row=row, column=col, sticky="nsew", padx=6, pady=6)

        top = tk.Frame(card, bg=self.CARD)
        top.pack(fill="x")
        tk.Label(top, text=provider.upper(), bg=self.CARD, fg=self.FG, font=("Helvetica", 11, "bold")).pack(side="left")
        existing = str(getattr(self.config, meta["key_attr"], "") or "")
        status = "Configured · Untested" if existing else "Not configured"
        self.status_text[provider] = status
        badge = tk.Label(
            top, text=status, bg="#10283a", fg=self.MUTED,
            font=("Helvetica", 8, "bold"), padx=8, pady=4,
        )
        badge.pack(side="right")
        self.status_labels[provider] = badge

        tk.Label(card, text=meta["role"], bg=self.CARD, fg=self.CYAN, font=("Helvetica", 8)).pack(anchor="w", pady=(2, 10))

        field = tk.Frame(card, bg=self.CARD)
        field.pack(fill="x")
        entry = tk.Entry(
            field, bg=self.FIELD, fg=self.FG, insertbackground=self.FG,
            relief="flat", show="•", font=("Courier", 10),
        )
        entry.pack(side="left", fill="x", expand=True, ipady=8, padx=(0, 8))
        if existing:
            entry.insert(0, existing)
        self.entries[provider] = entry

        model_field = tk.Frame(card, bg=self.CARD)
        model_field.pack(fill="x", pady=(9, 0))
        tk.Label(model_field, text="FAST MODEL ID", bg=self.CARD, fg=self.MUTED, font=("Helvetica", 7, "bold")).pack(anchor="w")
        model_entry = tk.Entry(
            model_field, bg=self.FIELD, fg=self.FG, insertbackground=self.FG,
            relief="flat", font=("Courier", 9),
        )
        model_entry.pack(fill="x", ipady=6)
        model_entry.insert(0, str(getattr(self.config, meta["model_attr"], "") or ""))
        self.model_entries[provider] = model_entry

        if meta.get("pro_model_attr"):
            tk.Label(model_field, text="PRO MODEL ID", bg=self.CARD, fg=self.MUTED, font=("Helvetica", 7, "bold")).pack(anchor="w", pady=(6, 0))
            pro_entry = tk.Entry(
                model_field, bg=self.FIELD, fg=self.FG, insertbackground=self.FG,
                relief="flat", font=("Courier", 9),
            )
            pro_entry.pack(fill="x", ipady=6)
            pro_entry.insert(0, str(getattr(self.config, meta["pro_model_attr"], "") or ""))
            self.pro_model_entries[provider] = pro_entry

        btn = tk.Button(
            field, text="SHOW",
            bg="#17364b", fg="#ccefff", activebackground="#24516c",
            activeforeground="#ffffff", relief="flat", padx=10,
            command=lambda p=provider: self._toggle_visibility(p),
        )
        btn.pack(side="right")
        self.show_btns[provider] = btn

        ttk.Button(
            card, text="TEST CONNECTION", style="J.TButton",
            command=lambda p=provider: self.test_provider(p),
        ).pack(anchor="w", pady=(12, 0))

    def _build_voice_tab(self, parent) -> None:
        tk = self._tk
        frame = tk.Frame(parent, bg=self.CARD, highlightbackground=self.BORDER, highlightthickness=1, padx=24, pady=20)
        frame.pack(fill="both", expand=True, padx=10, pady=14)

        self.vars["voice_wake_word"] = tk.StringVar(value=self.config.voice_wake_word)
        self.vars["voice_language_mode"] = tk.StringVar(value=self.config.voice_language_mode)
        self.vars["tts_voice"] = tk.StringVar(value=self.config.tts_voice)
        self.vars["voice_stt_provider"] = tk.StringVar(value=self.config.voice_stt_provider)
        self.vars["voice_auto_start"] = tk.BooleanVar(value=self.config.voice_auto_start)
        self.vars["voice_barge_in_enabled"] = tk.BooleanVar(value=self.config.voice_barge_in_enabled)
        self.vars["voice_allow_online_stt"] = tk.BooleanVar(value=self.config.voice_allow_online_stt)

        rows = [
            ("Wake Word", "voice_wake_word"),
            ("Language Mode (hinglish / hindi / english)", "voice_language_mode"),
            ("TTS Voice (edge-tts)", "tts_voice"),
            ("STT Provider (auto / faster_whisper / vosk / online)", "voice_stt_provider"),
        ]
        for label_txt, key in rows:
            tk.Label(frame, text=label_txt, bg=self.CARD, fg=self.MUTED, font=("Helvetica", 9, "bold")).pack(anchor="w", pady=(10, 3))
            tk.Entry(frame, textvariable=self.vars[key], bg=self.FIELD, fg=self.FG, insertbackground=self.FG, relief="flat", font=("Courier", 10)).pack(fill="x", ipady=7)

        for label_txt, key in [
            ("Auto-start continuous listening on launch", "voice_auto_start"),
            ("Enable barge-in interruption while speaking", "voice_barge_in_enabled"),
            ("Allow online STT fallback (requires internet)", "voice_allow_online_stt"),
        ]:
            tk.Checkbutton(
                frame, text=label_txt, variable=self.vars[key],
                bg=self.CARD, fg=self.FG, selectcolor=self.FIELD,
                activebackground=self.CARD, activeforeground=self.CYAN,
                font=("Helvetica", 10),
            ).pack(anchor="w", pady=(10, 0))

    def _build_automation_tab(self, parent) -> None:
        tk = self._tk
        frame = tk.Frame(parent, bg=self.CARD, highlightbackground=self.BORDER, highlightthickness=1, padx=24, pady=20)
        frame.pack(fill="both", expand=True, padx=10, pady=14)

        self.vars["hud_enabled"] = tk.BooleanVar(value=self.config.hud_enabled)
        self.vars["auto_heal"] = tk.BooleanVar(value=self.config.auto_heal)
        self.vars["auto_skill_synthesis"] = tk.BooleanVar(value=self.config.auto_skill_synthesis)
        self.vars["proactive_enabled"] = tk.BooleanVar(value=self.config.proactive_enabled)
        self.vars["mcp_enabled"] = tk.BooleanVar(value=self.config.mcp_enabled)
        self.vars["browser_auto_install"] = tk.BooleanVar(value=self.config.browser_auto_install)
        self.vars["auto_backup"] = tk.BooleanVar(value=self.config.auto_backup)

        for label_txt, key in [
            ("Show floating holographic orb HUD", "hud_enabled"),
            ("Enable safe self-healing recovery", "auto_heal"),
            ("Enable sandboxed auto-skill synthesis", "auto_skill_synthesis"),
            ("Enable proactive system monitoring", "proactive_enabled"),
            ("Enable MCP external tool bridge", "mcp_enabled"),
            ("Allow automatic Playwright Chromium install", "browser_auto_install"),
            ("Enable automatic local backups", "auto_backup"),
        ]:
            tk.Checkbutton(
                frame, text=label_txt, variable=self.vars[key],
                bg=self.CARD, fg=self.FG, selectcolor=self.FIELD,
                activebackground=self.CARD, activeforeground=self.CYAN,
                font=("Helvetica", 10),
            ).pack(anchor="w", pady=(9, 0))

        tk.Label(
            frame,
            text="\nSAFETY GUARDRAILS (IMMUTABLE)\n"
                 "• Destructive shell commands are hard-blocked.\n"
                 "• Sensitive actions (delete, shutdown, taskkill, MCP tools) require explicit confirmation.\n"
                 "• core/safety.py and core/supervisor.py cannot be modified by self-healing.",
            bg=self.CARD, fg=self.MUTED, font=("Helvetica", 9), justify="left",
        ).pack(anchor="w", pady=(14, 0))

    def _build_diagnostics_tab(self, parent) -> None:
        tk, ttk = self._tk, self._ttk
        frame = tk.Frame(parent, bg=self.CARD, highlightbackground=self.BORDER, highlightthickness=1, padx=20, pady=16)
        frame.pack(fill="both", expand=True, padx=10, pady=14)

        txt = tk.Text(
            frame, bg=self.FIELD, fg=self.FG, relief="flat",
            font=("Courier", 9), height=20, wrap="word",
        )
        txt.pack(fill="both", expand=True, pady=(0, 12))

        def refresh() -> None:
            report = collect_platform_report(self.config.base_dir)
            lines = [
                f"OS: {report['os']['system']} {report['os']['release']} ({report['os']['machine']})",
                f"Python: {report['os']['python']}",
                f"CPU Cores: {report['resources']['cpu_count']}",
                f"RAM Total (GB): {report['resources']['ram_total_gb']}",
                f"Disk Free (GB): {report['resources']['disk_free_gb']}",
                f"Recommended Profile: {report['recommended_profile']}",
                f"GUI Ready: {report['gui']['gui_ready']} (tkinter={report['gui']['tkinter_available']})",
                f"Audio Inputs: {report['audio']['input_count']}  |  Outputs: {report['audio']['output_count']}",
                f"Credential Store: {self.cred_store.backend_name}",
                f"Logs Directory: {self.config.logs_dir}",
            ]
            txt.configure(state="normal")
            txt.delete("1.0", "end")
            txt.insert("1.0", "\n".join(lines))
            txt.configure(state="disabled")

        def run_backup() -> None:
            res = BackupManager(self.config.base_dir).create_backup(include_env=False)
            if res.get("ok"):
                self._messagebox.showinfo("Backup Complete", f"Backed up {res['files']} files to:\n{res['path']}", parent=self.root)
            else:
                self._messagebox.showerror("Backup Failed", str(res.get("error")), parent=self.root)

        bar = tk.Frame(frame, bg=self.CARD)
        bar.pack(fill="x")
        ttk.Button(bar, text="REFRESH DIAGNOSTICS", style="J.TButton", command=refresh).pack(side="left")
        ttk.Button(bar, text="BACKUP DATA NOW", style="J.TButton", command=run_backup).pack(side="right")
        refresh()

    def _toggle_visibility(self, provider: str) -> None:
        entry = self.entries[provider]
        btn = self.show_btns[provider]
        hidden = bool(entry.cget("show"))
        entry.configure(show="" if hidden else "•")
        btn.configure(text="HIDE" if hidden else "SHOW")

    def _set_status(self, provider: str, text: str, ok: Optional[bool] = None) -> None:
        self.status_text[provider] = text
        label = self.status_labels[provider]
        color = self.MUTED if ok is None else (self.GREEN if ok else self.RED)
        label.configure(text=text, fg=color)

    def save(self) -> None:
        env_path = self.config.base_dir / ".env"
        try:
            for provider, meta in PROVIDERS.items():
                key = self.entries[provider].get().strip()
                self.cred_store.set_secret(meta["env"], key, mirror_env=True)
                setattr(self.config, meta["key_attr"], key)
                model = self.model_entries[provider].get().strip()
                if not model:
                    raise ValueError(f"{provider} fast model ID cannot be empty.")
                save_env_key(meta["model_env"], model, env_path)
                setattr(self.config, meta["model_attr"], model)
                if meta.get("pro_model_attr"):
                    pro_model = self.pro_model_entries[provider].get().strip()
                    if not pro_model:
                        raise ValueError(f"{provider} pro model ID cannot be empty.")
                    save_env_key(meta["pro_model_env"], pro_model, env_path)
                    setattr(self.config, meta["pro_model_attr"], pro_model)
                self._set_status(provider, "Configured · Untested" if key else "Not configured", None)

            # Persist voice & automation settings
            str_map = {
                "voice_wake_word": "VOICE_WAKE_WORD",
                "voice_language_mode": "VOICE_LANGUAGE_MODE",
                "tts_voice": "JARVIS_TTS_VOICE",
                "voice_stt_provider": "VOICE_STT_PROVIDER",
            }
            for attr, env_key in str_map.items():
                val = str(self.vars[attr].get()).strip()  # type: ignore[union-attr]
                save_env_key(env_key, val, env_path)
                setattr(self.config, attr, val)

            bool_map = {
                "voice_auto_start": "VOICE_AUTO_START",
                "voice_barge_in_enabled": "VOICE_BARGE_IN_ENABLED",
                "voice_allow_online_stt": "VOICE_ALLOW_ONLINE_STT",
                "hud_enabled": "JARVIS_HUD_ENABLED",
                "auto_heal": "JARVIS_AUTO_HEAL",
                "auto_skill_synthesis": "JARVIS_AUTO_SKILL_SYNTHESIS",
                "proactive_enabled": "JARVIS_PROACTIVE_ENABLED",
                "mcp_enabled": "MCP_ENABLED",
                "browser_auto_install": "JARVIS_BROWSER_AUTO_INSTALL",
                "auto_backup": "JARVIS_AUTO_BACKUP",
            }
            for attr, env_key in bool_map.items():
                val = bool(self.vars[attr].get())  # type: ignore[union-attr]
                save_env_key(env_key, "true" if val else "false", env_path)
                setattr(self.config, attr, val)

            if self.on_saved:
                self.on_saved()
            self._messagebox.showinfo("JARVIS Settings", "Settings saved securely.", parent=self.root)
        except Exception as exc:
            self._messagebox.showerror("Save failed", f"Could not save settings: {exc}", parent=self.root)

    def test_provider(self, provider: str) -> None:
        return

    def _legacy_test_provider_disabled(self, provider: str) -> None:
        key = self.entries[provider].get().strip()
        if not key:
            self._set_status(provider, "Not configured", False)
            return
        meta = PROVIDERS[provider]
        checks = [("Fast", self.model_entries[provider].get().strip())]
        if meta.get("pro_model_attr"):
            checks.append(("Pro", self.pro_model_entries[provider].get().strip()))
        self._set_status(provider, "Checking…", None)

        def worker() -> None:
            results = []
            for tier_name, model_id in checks:
                ok, detail = check_provider_connection(
                    provider,
                    key,
                    gemini_api_version=self.config.gemini_api_version,
                    model=model_id,
                )
                results.append((tier_name, ok, detail))
            all_ok = all(item[1] for item in results)
            summary = " · ".join(
                f"{tier}: {'Active' if ok else detail}" for tier, ok, detail in results
            )
            try:
                self.root.after(
                    0,
                    lambda: self._set_status(provider, summary, all_ok),
                )
            except self._tk.TclError:
                pass

        threading.Thread(target=worker, daemon=True).start()

    def test_all(self) -> None:
        return

    def close(self) -> None:
        try:
            self.root.destroy()
        except Exception:
            pass


def open_settings(config: JarvisConfig, on_saved: Optional[Callable[[], None]] = None) -> None:
    """Open the settings UI; safely handles missing tkinter on headless systems."""
    try:
        import tkinter  # noqa: F401
    except ImportError:
        print("[JARVIS] Settings GUI requires tkinter. Edit .env or install python3-tk.", flush=True)
        return
    SettingsWindow(config, on_saved=on_saved)
