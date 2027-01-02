"""Unified zero-dependency local Dashboard & Control Center on 127.0.0.1:8765."""
from __future__ import annotations

import hmac
import html
import json
from pathlib import Path
import secrets
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, Dict, Optional
from urllib.parse import urlsplit


class _DaemonHTTPServer(ThreadingHTTPServer):
    daemon_threads = True


VOICE_CHOICES = [
    ("en-IN-PrabhatNeural", "Prabhat — Natural Indian Male (English / Hinglish)"),
    ("hi-IN-MadhurNeural", "Madhur — Natural Indian Male (Hindi)"),
    ("en-US-GuyNeural", "Guy — Natural US Male"),
    ("en-GB-RyanNeural", "Ryan — Natural UK Male"),
]

PROVIDER_META = [
    ("cerebras", "Cerebras", "Ultra-fast inference"),
    ("groq", "Groq", "Low-latency voice & chat"),
    ("gemini", "Gemini", "Multimodal vision & reasoning"),
    ("openrouter", "OpenRouter", "Multi-model fallback hub"),
    ("nvidia", "NVIDIA", "NVIDIA NIM hosted models"),
]


class StatusDashboard:
    def __init__(
        self,
        host: str,
        port: int,
        snapshot_fn: Callable[[], Dict[str, object]],
        rollback_fn: Callable[[str], Dict[str, object]],
        settings_get_fn: Optional[Callable[[], Dict[str, object]]] = None,
        settings_save_fn: Optional[Callable[[Dict[str, object]], Dict[str, object]]] = None,
        test_provider_fn: Optional[Callable[[str, str], Dict[str, object]]] = None,
        memory_prune_fn: Optional[Callable[[], Dict[str, object]]] = None,
        quit_fn: Optional[Callable[[], None]] = None,
        voice_toggle_fn: Optional[Callable[[], Dict[str, object]]] = None,
        hud_toggle_fn: Optional[Callable[[], Dict[str, object]]] = None,
        chat_fn: Optional[Callable[[str], str]] = None,
        routine_delete_fn: Optional[Callable[[object], Dict[str, object]]] = None,
        test_voice_fn: Optional[Callable[[], Dict[str, object]]] = None,
        update_check_fn: Optional[Callable[[], Dict[str, object]]] = None,
    ):
        self.host = host
        self.port = port
        self.snapshot_fn = snapshot_fn
        self.rollback_fn = rollback_fn
        self.settings_get_fn = settings_get_fn
        self.settings_save_fn = settings_save_fn
        self.test_provider_fn = test_provider_fn
        self.memory_prune_fn = memory_prune_fn
        self.quit_fn = quit_fn
        self.voice_toggle_fn = voice_toggle_fn
        self.hud_toggle_fn = hud_toggle_fn
        self.chat_fn = chat_fn
        self.routine_delete_fn = routine_delete_fn
        self.test_voice_fn = test_voice_fn
        self.update_check_fn = update_check_fn
        self.csrf_token = secrets.token_urlsafe(24)
        self._server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    @property
    def url(self) -> str:
        port = int(self._server.server_address[1]) if self._server else self.port
        display_host = "127.0.0.1" if self.host == "0.0.0.0" else self.host
        return f"http://{display_host}:{port}"

    def _safe_settings(self, data: Dict[str, object]) -> Dict[str, object]:
        if self.settings_get_fn:
            try:
                raw = self.settings_get_fn()
                if isinstance(raw, dict):
                    return raw
            except Exception:
                pass
        cfg = data.get("config", {}) if isinstance(data.get("config"), dict) else {}
        configured_list = set(cfg.get("cloud_keys_configured", []) or [])
        return {
            "version": cfg.get("version", ""),
            "providers": {p: (p in configured_list) for p, _, _ in PROVIDER_META},
            "tts_voice": "en-IN-PrabhatNeural",
            "voice_wake_word": "hey jarvis",
            "voice_follow_up_sec": 10,
            "voice_language_mode": "hinglish",
            "voice_stt_provider": "tinyasr",
            "voice_barge_in_enabled": True,
            "voice_allow_online_stt": False,
            "voice_auto_start": False,
            "hud_enabled": True,
            "sound_cues_enabled": True,
            "proactive_enabled": True,
            "browser_auto_install": False,
            "auto_backup": True,
        }

    def _render_html(self) -> str:
        data = self.snapshot_fn()
        settings = self._safe_settings(data)
        providers_status = data.get("providers", {}) if isinstance(data.get("providers"), dict) else {}
        voice_info = data.get("voice", {}) if isinstance(data.get("voice"), dict) else {}
        v_on = bool(voice_info.get("enabled", False))
        hud_info = data.get("hud", {}) if isinstance(data.get("hud"), dict) else {}
        hud_on = bool(hud_info.get("running", hud_info.get("enabled", settings.get("hud_enabled", True))))
        cfg_version = html.escape(str(settings.get("version") or (data.get("config", {}) or {}).get("version", "")))
        has_settings_api = self.settings_save_fn is not None

        prov_configured = settings.get("providers", {}) if isinstance(settings.get("providers"), dict) else {}
        masked_keys = settings.get("masked_keys", {}) if isinstance(settings.get("masked_keys"), dict) else {}
        provider_cards = []
        for pid, pname, pdesc in PROVIDER_META:
            is_cfg = bool(prov_configured.get(pid, False))
            masked = str(masked_keys.get(pid, "") or "")
            badge_cls = "badge ok" if is_cfg else "badge"
            badge_txt = "Configured" if is_cfg else "Not configured"
            ptel = providers_status.get(pid, {}) if isinstance(providers_status.get(pid), dict) else {}
            calls = ptel.get("success_count", 0)
            avg_ms = ptel.get("avg_latency_ms")
            if avg_ms:
                tel_note = f"{calls} ok · {avg_ms}ms avg"
            elif calls:
                tel_note = f"{calls} ok"
            elif is_cfg and masked:
                tel_note = f"Saved ({masked})"
            elif is_cfg:
                tel_note = "Saved"
            else:
                tel_note = "Not configured"
            placeholder = (
                f"Saved ({masked}) — paste new key to replace"
                if (is_cfg and masked)
                else ("Saved — paste new key to replace" if is_cfg else "Paste API key...")
            )
            init_val = masked if (is_cfg and masked) else ("••••••••saved" if is_cfg else "")
            init_type = "text" if is_cfg else "password"
            init_masked = "1" if is_cfg else "0"
            provider_cards.append(f"""
            <div class="card provider-card">
              <div class="row-between">
                <div>
                  <h3>{html.escape(pname)}</h3>
                  <div class="muted small">{html.escape(pdesc)}</div>
                </div>
                <span class="{badge_cls}" id="badge-{pid}">{badge_txt}</span>
              </div>
              <div class="key-row">
                <input type="{init_type}" id="key-{pid}" value="{html.escape(init_val, quote=True)}" data-masked="{init_masked}" data-mask-val="{html.escape(init_val, quote=True)}" placeholder="{html.escape(placeholder, quote=True)}" autocomplete="off" onfocus="onKeyFocus(this)" oninput="onKeyInput(this)" onblur="onKeyBlur(this)" />
                <button type="button" class="btn-ghost" onclick="toggleKey('{pid}', this)">Show</button>
              </div>
              <div class="row-between" style="margin-top:10px;">
                <span class="muted small" id="status-{pid}">{html.escape(tel_note)}</span>
                <div class="btn-group">
                  <button type="button" class="btn-ghost" onclick="testProvider('{pid}')">Test</button>
                  <button type="button" class="btn-sm" onclick="saveSingleKey('{pid}')">Save</button>
                </div>
              </div>
            </div>""")
        providers_html = "".join(provider_cards)

        current_voice = str(settings.get("tts_voice", "en-IN-PrabhatNeural"))
        voice_opts = "".join(
            f"<option value='{html.escape(vid)}' {'selected' if vid == current_voice else ''}>{html.escape(vlabel)}</option>"
            for vid, vlabel in VOICE_CHOICES
        )
        if current_voice not in {v for v, _ in VOICE_CHOICES}:
            voice_opts += f"<option value='{html.escape(current_voice)}' selected>{html.escape(current_voice)} (Custom)</option>"

        cur_lang = str(settings.get("voice_language_mode", "hinglish"))
        auto_mic_checked = "checked" if bool(settings.get("voice_auto_start", False)) else ""
        sound_cues_checked = "checked" if bool(settings.get("sound_cues_enabled", True)) else ""
        online_stt_checked = "checked" if bool(settings.get("voice_allow_online_stt", False)) else ""
        start_win_checked = "checked" if bool(settings.get("start_with_windows", False)) else ""
        orb_checked = "checked" if hud_on else ""
        mic_checked = "checked" if v_on else ""

        cur_mic = str(settings.get("voice_input_device", "") or "").strip()
        raw_mics = settings.get("input_devices", []) if isinstance(settings.get("input_devices"), list) else []
        mic_opts_list = [f"<option value='' {'selected' if not cur_mic else ''}>System Default Microphone</option>"]
        seen_mic_vals = {""}
        for dev in raw_mics[:20]:
            if isinstance(dev, dict):
                idx_str = str(dev.get("index", ""))
                dname = str(dev.get("name") or f"Mic {idx_str}").strip()
                suffix = " (Default)" if dev.get("is_default") else ""
                if idx_str and idx_str not in seen_mic_vals:
                    seen_mic_vals.add(idx_str)
                    sel = "selected" if (cur_mic == idx_str or (cur_mic and cur_mic.lower() in dname.lower())) else ""
                    mic_opts_list.append(
                        f"<option value='{html.escape(idx_str, quote=True)}' {sel}>{html.escape(dname + suffix)}</option>"
                    )
        if cur_mic and cur_mic not in seen_mic_vals:
            mic_opts_list.append(
                f"<option value='{html.escape(cur_mic, quote=True)}' selected>{html.escape(cur_mic)} (Saved)</option>"
            )
        mic_device_opts = "".join(mic_opts_list)

        email_addr = html.escape(str(settings.get("email_address") or ""), quote=True)
        email_configured = bool(settings.get("email_configured", False))
        email_badge_cls = "badge ok" if email_configured else "badge"
        email_badge_txt = "Configured" if email_configured else "Not configured"

        routines_list = data.get("routines", []) if isinstance(data.get("routines"), list) else []
        routine_rows = []
        for r in routines_list[:10]:
            if isinstance(r, dict):
                rid = int(r.get("id", 0))
                rname = html.escape(str(r.get("name") or r.get("trigger") or "Routine"))
                rsteps = html.escape(" → ".join(str(s) for s in (r.get("steps") or [])[:5]))
                routine_rows.append(
                    f"<div class='mission-item'><div><strong>⚡ {rname}</strong><div class='muted small'>{rsteps}</div></div>"
                    f"<button type='button' class='btn-ghost' onclick='deleteRoutine({rid})'>Delete</button></div>"
                )
        initial_routines_html = (
            "".join(routine_rows)
            if routine_rows
            else "<div class='muted small'>Abhi koi custom voice routine nahi hai. Voice se bolo: &ldquo;Jab main Trading Mode bolu toh Chrome kholo aur volume 30% karo&rdquo;.</div>"
        )

        missions_list = data.get("missions", []) if isinstance(data.get("missions"), list) else []
        bg_jobs_list = data.get("background_jobs", []) if isinstance(data.get("background_jobs"), list) else []
        mission_rows = []
        for m in missions_list[:5]:
            if isinstance(m, dict):
                lbl = html.escape(str(m.get("label") or m.get("title") or "Scheduled Alarm"))
                st = html.escape(str(m.get("status") or "pending").upper())
                mission_rows.append(
                    f"<div class='mission-item'><span>⏰ {lbl}</span><span class='badge ok'>{st}</span></div>"
                )
        for j in bg_jobs_list[:5]:
            if isinstance(j, dict):
                title = html.escape(str(j.get("title") or "Background Mission"))
                st = str(j.get("status") or "running").upper()
                bcls = "badge ok" if st == "COMPLETED" else ("badge err" if st == "FAILED" else "badge")
                mission_rows.append(
                    f"<div class='mission-item'><span>⚡ {title}</span><span class='{bcls}'>{html.escape(st)}</span></div>"
                )
        initial_missions_html = (
            "".join(mission_rows)
            if mission_rows
            else "<div class='muted small'>Abhi koi active alarm ya background mission nahi hai. Voice se bolo: &ldquo;Subah 5 baje alarm lagao&rdquo; ya &ldquo;Background me AI trends par research karke report banao&rdquo;.</div>"
        )

        settings_disabled_note = "" if has_settings_api else "<div class='notice'>Settings save API is not attached in this standalone instance.</div>"

        return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>JARVIS Control Center</title>
<style>
  :root {{
    --bg: #040913;
    --surface: rgba(11, 21, 38, 0.92);
    --surface-2: rgba(15, 29, 50, 0.88);
    --border: rgba(56, 189, 248, 0.22);
    --border-strong: rgba(0, 217, 255, 0.55);
    --text: #eaf6ff;
    --muted: #8ea9c7;
    --cyan: #00d9ff;
    --accent: #0ea5e9;
    --green: #34d399;
    --red: #fb7185;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    font-family: 'Segoe UI', system-ui, -apple-system, sans-serif;
    background:
      radial-gradient(ellipse at 85% 0%, rgba(14, 165, 233, 0.16) 0%, transparent 55%),
      radial-gradient(ellipse at 10% 100%, rgba(0, 217, 255, 0.10) 0%, transparent 50%),
      var(--bg);
    color: var(--text);
    min-height: 100vh;
    padding: 28px 36px 44px;
  }}
  .wrap {{ width: 100%; max-width: 1120px; margin: 0 auto; }}
  header {{
    display: flex; align-items: center; justify-content: space-between;
    gap: 18px; margin-bottom: 24px; padding: 16px 22px;
    background: var(--surface); border: 1px solid var(--border);
    border-radius: 16px; box-shadow: 0 10px 30px rgba(0, 0, 0, 0.35);
  }}
  .brand {{ display: flex; align-items: center; gap: 14px; }}
  .brand-avatar {{ width: 46px; height: 46px; border-radius: 50%; border: 1.5px solid var(--border-strong); box-shadow: 0 0 18px rgba(0,217,255,.32); background: #010203; }}
  .brand h1 {{ margin: 0; font-size: 1.35rem; letter-spacing: .02em; color: var(--cyan); display: flex; align-items: center; gap: 10px; }}
  .live-dot {{ width: 10px; height: 10px; border-radius: 50%; background: #475569; display: inline-block; }}
  .live-dot.on {{ background: #00ffb8; box-shadow: 0 0 12px #00ffb8; }}
  .sub {{ color: var(--muted); font-size: .84rem; margin-top: 3px; }}
  .tabs {{ display: flex; gap: 10px; margin-bottom: 22px; flex-wrap: wrap; }}
  .tab {{
    background: var(--surface); color: var(--muted); border: 1px solid var(--border);
    border-radius: 12px; padding: 10px 20px; font-size: .9rem; font-weight: 600;
    cursor: pointer; transition: all .18s ease;
  }}
  .tab:hover {{ color: var(--text); border-color: var(--border-strong); transform: translateY(-1px); }}
  .tab.active {{
    background: linear-gradient(135deg, rgba(0,217,255,.20), rgba(14,165,233,.32));
    color: #fff; border-color: var(--cyan); box-shadow: 0 0 16px rgba(0, 217, 255, 0.22);
  }}
  .panel {{ display: none; }}
  .panel.active {{ display: block; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 18px; }}
  .card {{
    background: var(--surface); border: 1px solid var(--border);
    border-radius: 16px; padding: 22px 24px; margin-bottom: 18px;
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.28);
  }}
  .grid .card {{ margin-bottom: 0; }}
  .card h2 {{ font-size: 1rem; color: #7dd3fc; margin: 0 0 16px; letter-spacing: .01em; }}
  .card h3 {{ font-size: .96rem; color: var(--text); margin: 0 0 4px; }}
  .row-between {{ display: flex; align-items: center; justify-content: space-between; gap: 14px; }}
  .badge {{ font-size: .75rem; font-weight: 600; padding: 4px 11px; border-radius: 999px; background: #162436; color: var(--muted); border: 1px solid #263b54; white-space: nowrap; }}
  .badge.ok {{ background: rgba(52,211,153,.14); color: var(--green); border-color: rgba(52,211,153,.42); }}
  .badge.err {{ background: rgba(251,113,133,.14); color: var(--red); border-color: rgba(251,113,133,.42); }}
  .muted {{ color: var(--muted); }}
  .small {{ font-size: .82rem; line-height: 1.45; }}
  .key-row {{ display: flex; gap: 10px; margin-top: 12px; }}
  input[type=password], input[type=text], select {{
    width: 100%; background: #060e1a; border: 1px solid var(--border); color: var(--text);
    border-radius: 10px; padding: 10px 13px; font-size: .9rem; outline: none; transition: border-color .15s;
  }}
  input:focus, select:focus {{ border-color: var(--cyan); box-shadow: 0 0 0 2px rgba(0, 217, 255, 0.14); }}
  button {{ background: var(--accent); color: #fff; border: none; border-radius: 10px; padding: 9px 16px; font-size: .86rem; font-weight: 600; cursor: pointer; transition: filter .15s; }}
  button:hover {{ filter: brightness(1.12); }}
  .btn-sm {{ padding: 7px 14px; font-size: .82rem; }}
  .btn-ghost {{ background: #112238; color: #cfe9ff; border: 1px solid var(--border); padding: 7px 13px; font-size: .82rem; }}
  .btn-group {{ display: flex; gap: 8px; }}
  .field {{ margin-bottom: 16px; }}
  .field label {{ display: block; font-size: .84rem; color: #9bd8ff; margin-bottom: 7px; font-weight: 600; }}
  .switch-list {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 14px; }}
  .switch-row {{ display: flex; align-items: center; justify-content: space-between; gap: 16px; background: var(--surface-2); border: 1px solid var(--border); border-radius: 12px; padding: 16px 18px; }}
  .switch-title {{ font-size: .94rem; font-weight: 600; color: var(--text); margin-bottom: 3px; }}
  .switch {{ position: relative; display: inline-block; width: 50px; height: 28px; flex-shrink: 0; }}
  .switch input {{ opacity: 0; width: 0; height: 0; }}
  .slider {{ position: absolute; cursor: pointer; inset: 0; background: #1e324a; border: 1px solid #335070; border-radius: 999px; transition: .2s; }}
  .slider:before {{ position: absolute; content: ""; height: 20px; width: 20px; left: 3px; bottom: 3px; background: #cbd5e1; border-radius: 50%; transition: .2s; }}
  .switch input:checked + .slider {{ background: rgba(0,217,255,.28); border-color: var(--cyan); box-shadow: 0 0 12px rgba(0,217,255,.35); }}
  .switch input:checked + .slider:before {{ transform: translateX(22px); background: var(--cyan); }}
  .notice {{ background: rgba(251,191,36,.12); border: 1px solid rgba(251,191,36,.35); color: #fde68a; padding: 12px 16px; border-radius: 12px; font-size: .86rem; margin-bottom: 18px; }}
  .mission-list {{ display: flex; flex-direction: column; gap: 10px; }}
  .mission-item {{ display: flex; align-items: center; justify-content: space-between; gap: 12px; background: var(--surface-2); border: 1px solid var(--border); border-radius: 10px; padding: 11px 14px; font-size: .88rem; }}
  .chat-log {{ display: flex; flex-direction: column; gap: 10px; min-height: 240px; max-height: 420px; overflow-y: auto; padding: 12px; background: #050c17; border: 1px solid var(--border); border-radius: 12px; margin-bottom: 12px; }}
  .chat-msg {{ padding: 10px 14px; border-radius: 12px; font-size: .9rem; line-height: 1.48; white-space: pre-wrap; max-width: 88%; }}
  .chat-msg.user {{ align-self: flex-end; background: rgba(14,165,233,.22); border: 1px solid rgba(56,189,248,.4); }}
  .chat-msg.bot {{ align-self: flex-start; background: var(--surface-2); border: 1px solid var(--border); }}
  .update-banner {{ display: none; align-items: center; justify-content: space-between; gap: 12px; background: rgba(0,217,255,.10); border: 1px solid var(--border-strong); color: #e0f9ff; padding: 12px 16px; border-radius: 12px; margin-bottom: 16px; font-size: .88rem; }}
  .update-banner a {{ color: #00e5ff; font-weight: 700; text-decoration: none; }}
  .toast {{ position: fixed; bottom: 22px; right: 24px; background: #0d233a; border: 1px solid var(--cyan); color: #fff; padding: 11px 17px; border-radius: 12px; font-size: .86rem; box-shadow: 0 10px 30px rgba(0,0,0,.48); display: none; z-index: 99; }}
  @media (max-width: 720px) {{
    body {{ padding: 16px; }}
    .grid, .switch-list {{ grid-template-columns: 1fr; }}
  }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div class="brand">
      <svg class="brand-avatar" viewBox="0 0 64 64" fill="none" xmlns="http://www.w3.org/2000/svg" aria-label="JARVIS">
        <circle cx="32" cy="32" r="24" stroke="#00d9ff" stroke-width="2.2" opacity="0.85"/>
        <circle cx="32" cy="32" r="16" stroke="#67e8f9" stroke-width="1.6" stroke-dasharray="18 8"/>
        <circle cx="32" cy="32" r="8" fill="#074b72" stroke="#00d9ff" stroke-width="2"/>
        <circle cx="32" cy="32" r="3.5" fill="#ecfeff"/>
      </svg>
      <div>
        <h1>JARVIS Control Center <span class="live-dot {'on' if v_on else ''}" id="hdr-live-dot"></span></h1>
        <div class="sub">v{cfg_version}</div>
      </div>
    </div>
    <div class="btn-group">
      <button type="button" class="btn-ghost" onclick="checkUpdate(this)">Check Updates</button>
      <button type="button" class="btn-ghost" style="border-color:rgba(251,113,133,.45);color:#fecdd3;" onclick="quitJarvis()">Quit</button>
    </div>
  </header>

  <div id="update-banner" class="update-banner"></div>

  <nav class="tabs">
    <button type="button" class="tab active" onclick="showTab('voice', this)">Voice & Controls</button>
    <button type="button" class="tab" onclick="showTab('chat', this)">Command / Chat</button>
    <button type="button" class="tab" onclick="showTab('apis', this)">API Keys</button>
  </nav>

  {settings_disabled_note}

  <section id="panel-voice" class="panel active">
    <div class="card">
      <div class="switch-list">
        <div class="switch-row">
          <div>
            <div class="switch-title">Floating Orb</div>
            <div class="muted small" id="orb-state-txt">{'ON' if hud_on else 'OFF'}</div>
          </div>
          <label class="switch">
            <input type="checkbox" id="opt-hud_enabled" {orb_checked} onchange="toggleOrb(this)" />
            <span class="slider"></span>
          </label>
        </div>
        <div class="switch-row">
          <div>
            <div class="switch-title">Microphone</div>
            <div class="muted small" id="mic-state-txt">{'ON' if v_on else 'OFF'}</div>
          </div>
          <label class="switch">
            <input type="checkbox" id="opt-mic_live" {mic_checked} onchange="toggleMic(this)" />
            <span class="slider"></span>
          </label>
        </div>
        <div class="switch-row">
          <div>
            <div class="switch-title">Auto-Start Mic</div>
            <div class="muted small">Launch par mic apne aap ON ho</div>
          </div>
          <label class="switch">
            <input type="checkbox" id="opt-voice_auto_start" {auto_mic_checked} onchange="saveAutoMic(this)" />
            <span class="slider"></span>
          </label>
        </div>
        <div class="switch-row">
          <div>
            <div class="switch-title">Start with Windows</div>
            <div class="muted small">PC on hote hi JARVIS apne aap launch ho</div>
          </div>
          <label class="switch">
            <input type="checkbox" id="opt-start_with_windows" {start_win_checked} onchange="saveStartWithWindows(this)" />
            <span class="slider"></span>
          </label>
        </div>
        <div class="switch-row">
          <div>
            <div class="switch-title">Sci-Fi Sound Cues</div>
            <div class="muted small">Wake aur mission complete par Iron-Man chime</div>
          </div>
          <label class="switch">
            <input type="checkbox" id="opt-sound_cues_enabled" {sound_cues_checked} onchange="saveSoundCues(this)" />
            <span class="slider"></span>
          </label>
        </div>
        <div class="switch-row">
          <div>
            <div class="switch-title">Hybrid Fast STT (Groq)</div>
            <div class="muted small">Online hone par ~250ms Whisper STT (offline: TinyASR)</div>
          </div>
          <label class="switch">
            <input type="checkbox" id="opt-voice_allow_online_stt" {online_stt_checked} onchange="saveOnlineStt(this)" />
            <span class="slider"></span>
          </label>
        </div>
      </div>
    </div>

    <div class="card">
      <h2>Voice & Wake Word</h2>
      <div class="grid">
        <div class="field">
          <label for="opt-tts_voice">Voice (Male)</label>
          <select id="opt-tts_voice">{voice_opts}</select>
        </div>
        <div class="field">
          <label for="opt-voice_input_device">Microphone Device</label>
          <select id="opt-voice_input_device">{mic_device_opts}</select>
        </div>
        <div class="field">
          <label for="opt-voice_wake_word">Wake Word</label>
          <input type="text" id="opt-voice_wake_word" value="{html.escape(str(settings.get('voice_wake_word', 'hey jarvis')))}" />
        </div>
        <div class="field">
          <label for="opt-voice_language_mode">Language</label>
          <select id="opt-voice_language_mode">
            <option value="hinglish" {'selected' if cur_lang=='hinglish' else ''}>Hinglish (Hindi + English)</option>
            <option value="en" {'selected' if cur_lang=='en' else ''}>English</option>
            <option value="hi" {'selected' if cur_lang=='hi' else ''}>Hindi</option>
          </select>
        </div>
      </div>
      <div style="display:flex; justify-content:flex-end; gap:10px; margin-top:6px;">
        <button type="button" class="btn-ghost" onclick="testVoice()">Test Voice</button>
        <button type="button" onclick="savePreferences()">Save Settings</button>
      </div>
    </div>

    <div class="card">
      <h2>Active Alarms &amp; Background Missions</h2>
      <div id="live-missions-list" class="mission-list">{initial_missions_html}</div>
    </div>

    <div class="card">
      <h2>Custom Voice Routines</h2>
      <div id="live-routines-list" class="mission-list">{initial_routines_html}</div>
    </div>
  </section>

  <section id="panel-chat" class="panel">
    <div class="card">
      <h2>Silent Command / Text Chat</h2>
      <div id="chat-log" class="chat-log">
        <div class="chat-msg bot">Hello Boss! Bina mic ke bhi koi bhi command yahan type kar sakte hain — jaise &ldquo;morning protocol&rdquo;, &ldquo;Papa ka number 9876543210 save karo&rdquo;, ya &ldquo;Downloads folder smart organize karo&rdquo;.</div>
      </div>
      <div class="key-row" style="margin-top:0;">
        <input type="text" id="chat-input" placeholder="JARVIS ko command likho aur Enter dabao..." autocomplete="off" onkeydown="if(event.key==='Enter') sendChatCmd()" />
        <button type="button" id="chat-send-btn" onclick="sendChatCmd()">Send</button>
      </div>
    </div>
  </section>

  <section id="panel-apis" class="panel">
    <div class="grid">{providers_html}</div>
    <div style="margin-top:12px; margin-bottom:20px; display:flex; justify-content:flex-end;">
      <button type="button" onclick="saveAllKeys()">Save All Entered Keys</button>
    </div>

    <div class="card">
      <div class="row-between" style="margin-bottom:12px;">
        <div>
          <h2 style="margin:0;">Email Hub (IMAP / SMTP)</h2>
          <div class="muted small">Unread emails summarize aur voice-approved email bhejne ke liye (DPAPI encrypted)</div>
        </div>
        <span class="{email_badge_cls}" id="badge-email">{email_badge_txt}</span>
      </div>
      <div class="grid">
        <div class="field">
          <label for="opt-email_address">Email Address</label>
          <input type="text" id="opt-email_address" value="{email_addr}" placeholder="you@gmail.com" autocomplete="off" />
        </div>
        <div class="field">
          <label for="key-email_app_password">App Password</label>
          <input type="password" id="key-email_app_password" placeholder="{'Saved — paste new app password to replace' if email_configured else '16-character Gmail App Password'}" autocomplete="off" />
        </div>
      </div>
      <div style="display:flex; justify-content:flex-end; margin-top:6px;">
        <button type="button" onclick="saveEmailConfig()">Save Email Hub</button>
      </div>
    </div>
  </section>
</div>

<div id="toast" class="toast"></div>

<script>
const CSRF = '{self.csrf_token}';
const PROVIDER_IDS = {json.dumps([p for p, _, _ in PROVIDER_META])};

function toast(msg, ok=true) {{
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.style.borderColor = ok ? '#00d9ff' : '#fb7185';
  el.style.display = 'block';
  clearTimeout(window._tTimer);
  window._tTimer = setTimeout(() => el.style.display = 'none', 2800);
}}

function showTab(name, btn) {{
  document.querySelectorAll('.panel').forEach(p => p.classList.remove('active'));
  document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
  const target = document.getElementById('panel-' + name);
  if (target) target.classList.add('active');
  if (btn) btn.classList.add('active');
}}

function onKeyFocus(el) {{
  if (el && el.dataset.masked === '1') {{
    el.value = '';
    el.type = 'password';
    el.dataset.masked = '0';
  }}
}}

function onKeyInput(el) {{
  if (!el) return;
  if (el.dataset.masked === '1') {{
    el.dataset.masked = '0';
    el.type = 'password';
  }}
}}

function onKeyBlur(el) {{
  if (!el) return;
  if (!el.value.trim() && el.dataset.maskVal) {{
    el.value = el.dataset.maskVal;
    el.dataset.masked = '1';
    el.type = 'text';
  }}
}}

function toggleKey(pid, btn) {{
  const inp = document.getElementById('key-' + pid);
  if (!inp) return;
  if (inp.dataset.masked === '1') {{
    toast('Saved key is securely masked. Paste a new key to replace it.');
    return;
  }}
  if (inp.type === 'password') {{ inp.type = 'text'; btn.textContent = 'Hide'; }}
  else {{ inp.type = 'password'; btn.textContent = 'Show'; }}
}}

async function apiPost(url, payload) {{
  const res = await fetch(url, {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json', 'X-CSRF-Token': CSRF }},
    body: JSON.stringify(payload || {{}})
  }});
  const out = await res.json().catch(() => ({{ ok: false, error: 'Invalid response' }}));
  return {{ status: res.status, out }};
}}

function applySavedKeyUI(pid, out) {{
  const inp = document.getElementById('key-' + pid);
  const masked = (out && out.settings && out.settings.masked_keys && out.settings.masked_keys[pid]) || '••••••••saved';
  if (inp) {{
    inp.value = masked;
    inp.type = 'text';
    inp.dataset.masked = '1';
    inp.dataset.maskVal = masked;
    inp.placeholder = 'Saved (' + masked + ') — paste new key to replace';
  }}
  const b = document.getElementById('badge-' + pid);
  if (b) {{ b.textContent = 'Configured'; b.className = 'badge ok'; }}
  const st = document.getElementById('status-' + pid);
  if (st) {{ st.textContent = 'Saved (' + masked + ')'; }}
}}

async function saveSingleKey(pid) {{
  const inp = document.getElementById('key-' + pid);
  const isMasked = inp && inp.dataset.masked === '1';
  const val = inp ? inp.value.trim() : '';
  if (isMasked) {{ toast(pid.toUpperCase() + ' key is already saved.'); return; }}
  if (!val) {{ toast('Enter an API key for ' + pid + ' first.', false); return; }}
  const {{ out }} = await apiPost('/api/save-settings', {{ keys: {{ [pid]: val }} }});
  if (out.ok) {{
    applySavedKeyUI(pid, out);
    toast(pid.toUpperCase() + ' key saved.');
  }} else {{
    toast('Failed: ' + (out.error || 'unknown'), false);
  }}
}}

async function saveAllKeys() {{
  const keys = {{}};
  PROVIDER_IDS.forEach(pid => {{
    const el = document.getElementById('key-' + pid);
    if (!el || el.dataset.masked === '1') return;
    const v = el.value.trim();
    if (v) keys[pid] = v;
  }});
  if (!Object.keys(keys).length) {{ toast('No new keys entered.', false); return; }}
  const {{ out }} = await apiPost('/api/save-settings', {{ keys }});
  if (out.ok) {{
    Object.keys(keys).forEach(pid => applySavedKeyUI(pid, out));
    toast('Saved ' + Object.keys(keys).length + ' API key(s).');
  }} else {{
    toast('Save failed: ' + (out.error || 'unknown'), false);
  }}
}}

async function testProvider(pid) {{
  const st = document.getElementById('status-' + pid);
  const b = document.getElementById('badge-' + pid);
  if (st) st.textContent = 'Checking…';
  const inp = document.getElementById('key-' + pid);
  const isMasked = inp && inp.dataset.masked === '1';
  const rawVal = inp ? inp.value.trim() : '';
  const keyToSend = isMasked ? '' : rawVal;
  const {{ out }} = await apiPost('/api/test-provider', {{ provider: pid, api_key: keyToSend }});
  if (out.ok && keyToSend) {{
    // Auto-save a newly typed key once verified so the user never loses a working key
    const saved = await apiPost('/api/save-settings', {{ keys: {{ [pid]: keyToSend }} }});
    if (saved.out && saved.out.ok) applySavedKeyUI(pid, saved.out);
  }}
  if (st) st.textContent = out.detail || (out.ok ? 'API key verified' : 'Failed');
  if (b) {{
    b.textContent = out.ok ? 'Active' : 'Inactive';
    b.className = out.ok ? 'badge ok' : 'badge err';
  }}
  toast(pid.toUpperCase() + ': ' + (out.detail || (out.ok ? 'OK' : 'Failed')), !!out.ok);
}}

async function toggleOrb(el) {{
  if (el) el.disabled = true;
  const want = el ? !!el.checked : undefined;
  const {{ out }} = await apiPost('/api/hud-toggle', want === undefined ? {{}} : {{ enabled: want }});
  if (el) el.disabled = false;
  if (out.ok) {{
    const on = !!out.enabled;
    if (el) el.checked = on;
    const lbl = document.getElementById('orb-state-txt');
    if (lbl) lbl.textContent = on ? 'ON' : 'OFF';
    toast(on ? 'Floating Orb ON' : 'Floating Orb OFF');
  }} else {{
    if (el) el.checked = !el.checked;
    toast('Orb toggle failed: ' + (out.error || 'unavailable'), false);
  }}
}}

async function toggleMic(el) {{
  if (el) el.disabled = true;
  const want = el ? !!el.checked : undefined;
  const {{ out }} = await apiPost('/api/voice-toggle', want === undefined ? {{}} : {{ enabled: want }});
  if (el) el.disabled = false;
  if (out.ok) {{
    const on = !!out.enabled;
    if (el) el.checked = on;
    const lbl = document.getElementById('mic-state-txt');
    if (lbl) lbl.textContent = on ? 'ON' : 'OFF';
    const dot = document.getElementById('hdr-live-dot');
    if (dot) dot.className = on ? 'live-dot on' : 'live-dot';
    toast(on ? 'Mic ON' : 'Mic OFF');
  }} else {{
    if (el) el.checked = !el.checked;
    toast('Mic failed: ' + (out.error || 'unavailable'), false);
  }}
}}

async function saveAutoMic(el) {{
  const val = el ? !!el.checked : false;
  const {{ out }} = await apiPost('/api/save-settings', {{ prefs: {{ voice_auto_start: val }} }});
  toast(out.ok ? (val ? 'Auto-Start Mic ON' : 'Auto-Start Mic OFF') : 'Save failed', !!out.ok);
}}

async function saveSoundCues(el) {{
  const val = el ? !!el.checked : false;
  const {{ out }} = await apiPost('/api/save-settings', {{ prefs: {{ sound_cues_enabled: val }} }});
  toast(out.ok ? (val ? 'Sci-Fi Sound Cues ON' : 'Sci-Fi Sound Cues OFF') : 'Save failed', !!out.ok);
}}

async function saveOnlineStt(el) {{
  const val = el ? !!el.checked : false;
  const {{ out }} = await apiPost('/api/save-settings', {{ prefs: {{ voice_allow_online_stt: val }} }});
  toast(out.ok ? (val ? 'Hybrid Groq Whisper STT ON' : 'Offline TinyASR Only') : 'Save failed', !!out.ok);
}}

async function saveStartWithWindows(el) {{
  const val = el ? !!el.checked : false;
  const {{ out }} = await apiPost('/api/save-settings', {{ prefs: {{ start_with_windows: val }} }});
  if (out.ok) {{
    toast(val ? 'Start with Windows ON' : 'Start with Windows OFF');
  }} else {{
    if (el) el.checked = !val;
    toast('Startup toggle failed: ' + (out.error || 'unknown'), false);
  }}
}}

async function testVoice() {{
  const {{ out }} = await apiPost('/api/test-voice', {{}});
  toast(out.ok ? (out.detail || 'Testing voice...') : ('Voice test failed: ' + (out.error || 'unavailable')), !!out.ok);
}}

async function checkUpdate(btn) {{
  if (btn) {{ btn.disabled = true; btn.textContent = 'Checking…'; }}
  const {{ out }} = await apiPost('/api/check-update', {{}});
  if (btn) {{ btn.disabled = false; btn.textContent = 'Check Updates'; }}
  const banner = document.getElementById('update-banner');
  if (!out.ok) {{
    toast('Update check failed: ' + (out.reason || out.error || 'offline'), false);
    return;
  }}
  if (out.update_available) {{
    const dlUrl = out.setup_exe_url || out.release_url || '';
    if (banner) {{
      banner.textContent = '';
      const span = document.createElement('span');
      span.textContent = 'New JARVIS update available: ' + (out.latest_tag || out.latest_version);
      banner.appendChild(span);
      if (dlUrl) {{
        const a = document.createElement('a');
        a.href = dlUrl;
        a.target = '_blank';
        a.rel = 'noopener noreferrer';
        a.textContent = 'Download JARVIS-Setup.exe →';
        banner.appendChild(a);
      }}
      banner.style.display = 'flex';
    }}
    toast('New update available: ' + (out.latest_tag || out.latest_version));
  }} else {{
    if (banner) banner.style.display = 'none';
    toast('JARVIS is up to date (' + (out.latest_tag || out.current_version) + ').');
  }}
}}

function appendChatMsg(text, who) {{
  const log = document.getElementById('chat-log');
  if (!log) return;
  const div = document.createElement('div');
  div.className = 'chat-msg ' + (who === 'user' ? 'user' : 'bot');
  div.textContent = String(text || '');
  log.appendChild(div);
  log.scrollTop = log.scrollHeight;
}}

async function sendChatCmd() {{
  const inp = document.getElementById('chat-input');
  const btn = document.getElementById('chat-send-btn');
  const msg = inp ? inp.value.trim() : '';
  if (!msg) return;
  if (inp) inp.value = '';
  appendChatMsg(msg, 'user');
  if (btn) {{ btn.disabled = true; btn.textContent = '...'; }}
  const {{ out }} = await apiPost('/api/chat', {{ message: msg }});
  if (btn) {{ btn.disabled = false; btn.textContent = 'Send'; }}
  if (out.ok) {{
    appendChatMsg(out.reply || 'Done.', 'bot');
  }} else {{
    appendChatMsg('Error: ' + (out.error || 'Could not process command'), 'bot');
  }}
}}

async function saveEmailConfig() {{
  const addrEl = document.getElementById('opt-email_address');
  const pwdEl = document.getElementById('key-email_app_password');
  const addr = addrEl ? addrEl.value.trim() : '';
  const pwd = pwdEl ? pwdEl.value.trim() : '';
  if (!addr && !pwd) {{ toast('Enter your email address or app password first.', false); return; }}
  const payload = {{ prefs: {{}}, keys: {{}} }};
  if (addr) payload.prefs.email_address = addr;
  if (pwd) payload.keys.email_app_password = pwd;
  const {{ out }} = await apiPost('/api/save-settings', payload);
  if (out.ok) {{
    if (pwdEl) {{ pwdEl.value = ''; pwdEl.placeholder = 'Saved — paste new app password to replace'; }}
    const b = document.getElementById('badge-email');
    if (b && out.settings && out.settings.email_configured) {{ b.textContent = 'Configured'; b.className = 'badge ok'; }}
    toast('Email Hub settings saved securely.');
  }} else {{
    toast('Save failed: ' + (out.error || 'unknown'), false);
  }}
}}

async function deleteRoutine(rid) {{
  const {{ out }} = await apiPost('/api/routine-delete', {{ id: rid }});
  if (out.ok) {{
    renderRoutinesList(out.routines || []);
    toast('Routine deleted.');
  }} else {{
    toast('Could not delete routine.', false);
  }}
}}

function renderRoutinesList(routines) {{
  const box = document.getElementById('live-routines-list');
  if (!box) return;
  box.textContent = '';
  const list = Array.isArray(routines) ? routines.slice(0, 10) : [];
  if (!list.length) {{
    const empty = document.createElement('div');
    empty.className = 'muted small';
    empty.textContent = 'Abhi koi custom voice routine nahi hai. Voice se bolo: "Jab main Trading Mode bolu toh Chrome kholo aur volume 30% karo".';
    box.appendChild(empty);
    return;
  }}
  list.forEach(r => {{
    const row = document.createElement('div');
    row.className = 'mission-item';
    const left = document.createElement('div');
    const strong = document.createElement('strong');
    strong.textContent = '⚡ ' + String((r && (r.name || r.trigger)) || 'Routine');
    const steps = document.createElement('div');
    steps.className = 'muted small';
    steps.textContent = Array.isArray(r && r.steps) ? r.steps.slice(0, 5).join(' → ') : '';
    left.appendChild(strong);
    left.appendChild(steps);
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'btn-ghost';
    btn.textContent = 'Delete';
    btn.onclick = () => deleteRoutine(r.id);
    row.appendChild(left);
    row.appendChild(btn);
    box.appendChild(row);
  }});
}}

async function savePreferences() {{
  const prefs = {{}};
  ['tts_voice', 'voice_input_device', 'voice_wake_word', 'voice_language_mode'].forEach(id => {{
    const el = document.getElementById('opt-' + id);
    if (el) prefs[id] = typeof el.value === 'string' ? el.value.trim() : el.value;
  }});
  const {{ out }} = await apiPost('/api/save-settings', {{ prefs }});
  toast(out.ok ? 'Settings saved.' : ('Save failed: ' + (out.error || 'unknown')), !!out.ok);
}}

async function quitJarvis() {{
  if (!window.confirm('Close JARVIS now?')) return;
  await apiPost('/api/quit', {{}});
  toast('Closing JARVIS…');
}}

function renderMissionsList(missions, jobs) {{
  const box = document.getElementById('live-missions-list');
  if (!box) return;
  box.textContent = '';
  const items = [];
  (Array.isArray(missions) ? missions.slice(0, 5) : []).forEach(m => {{
    items.push({{ icon: '⏰', title: (m && (m.label || m.title)) || 'Scheduled Alarm', status: String((m && m.status) || 'pending').toUpperCase(), cls: 'badge ok' }});
  }});
  (Array.isArray(jobs) ? jobs.slice(0, 5) : []).forEach(j => {{
    const st = String((j && j.status) || 'running').toUpperCase();
    const cls = st === 'COMPLETED' ? 'badge ok' : (st === 'FAILED' ? 'badge err' : 'badge');
    items.push({{ icon: '⚡', title: (j && j.title) || 'Background Mission', status: st, cls }});
  }});
  if (!items.length) {{
    const empty = document.createElement('div');
    empty.className = 'muted small';
    empty.textContent = 'Abhi koi active alarm ya background mission nahi hai. Voice se bolo: "Subah 5 baje alarm lagao" ya "Background me AI trends par research karke report banao".';
    box.appendChild(empty);
    return;
  }}
  items.forEach(it => {{
    const row = document.createElement('div');
    row.className = 'mission-item';
    const left = document.createElement('span');
    left.textContent = it.icon + ' ' + it.title;
    const badge = document.createElement('span');
    badge.className = it.cls;
    badge.textContent = it.status;
    row.appendChild(left);
    row.appendChild(badge);
    box.appendChild(row);
  }});
}}

async function refreshLiveStatus() {{
  try {{
    const res = await fetch('/api/status');
    if (!res.ok) return;
    const data = await res.json();
    const v = data.voice || {{}};
    const h = data.hud || {{}};
    const dot = document.getElementById('hdr-live-dot');
    if (dot) dot.className = v.enabled ? 'live-dot on' : 'live-dot';
    const micChk = document.getElementById('opt-mic_live');
    const micLbl = document.getElementById('mic-state-txt');
    if (micChk && !micChk.disabled) micChk.checked = !!v.enabled;
    if (micLbl) micLbl.textContent = v.enabled ? 'ON' : 'OFF';
    const orbOn = (typeof h.running === 'boolean') ? h.running : (typeof h.enabled === 'boolean' ? h.enabled : null);
    if (orbOn !== null) {{
      const orbChk = document.getElementById('opt-hud_enabled');
      const orbLbl = document.getElementById('orb-state-txt');
      if (orbChk && !orbChk.disabled) orbChk.checked = orbOn;
      if (orbLbl) orbLbl.textContent = orbOn ? 'ON' : 'OFF';
    }}
    renderMissionsList(data.missions, data.background_jobs);
    renderRoutinesList(data.routines);
  }} catch (_e) {{}}
}}

setInterval(refreshLiveStatus, 3000);
</script>
</body>
</html>"""

    def start(self, open_browser: bool = False) -> bool:
        if self._server:
            if open_browser:
                webbrowser.open(self.url)
            return True
        dash = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:  # noqa: A002
                return

            def _send_json(self, code: int, payload: Dict[str, object]) -> None:
                body = json.dumps(payload, default=str).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _read_json_body(self) -> tuple[Optional[Dict[str, object]], Optional[tuple[int, str]]]:
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    return None, (400, "Invalid Content-Length")
                if length <= 0 or length > 65536:
                    return None, (400, "Invalid payload size")
                raw = self.rfile.read(length)
                try:
                    parsed = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    return None, (400, "Invalid JSON payload")
                if not isinstance(parsed, dict):
                    return None, (400, "Expected JSON object")
                return parsed, None

            def do_GET(self) -> None:  # noqa: N802
                route = urlsplit(self.path).path
                if route == "/api/status":
                    try:
                        body = json.dumps(dash.snapshot_fn(), indent=2, default=str).encode("utf-8")
                        code = 200
                    except Exception as exc:
                        body = json.dumps({"ok": False, "error": str(exc)}).encode("utf-8")
                        code = 500
                    self.send_response(code)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if route == "/api/settings":
                    try:
                        data = dash.snapshot_fn()
                        self._send_json(200, {"ok": True, "settings": dash._safe_settings(data)})
                    except Exception as exc:
                        self._send_json(500, {"ok": False, "error": str(exc)})
                    return
                if route in {"/", "/index.html"}:
                    body = dash._render_html().encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self) -> None:  # noqa: N802
                route = urlsplit(self.path).path
                if route not in {"/api/rollback", "/api/save-settings", "/api/test-provider", "/api/prune-memory", "/api/quit", "/api/voice-toggle", "/api/hud-toggle", "/api/chat", "/api/routine-delete", "/api/test-voice", "/api/check-update"}:
                    self.send_response(404)
                    self.end_headers()
                    return
                tok = self.headers.get("X-CSRF-Token", "")
                if not hmac.compare_digest(tok, dash.csrf_token):
                    self.send_response(403)
                    self.end_headers()
                    return
                parsed, err = self._read_json_body()
                if err:
                    self._send_json(err[0], {"ok": False, "error": err[1]})
                    return
                assert parsed is not None

                if route == "/api/rollback":
                    snap_id = str(parsed.get("id", "")).strip()
                    if not snap_id:
                        self._send_json(400, {"ok": False, "error": "Missing id"})
                        return
                    try:
                        raw_res = dash.rollback_fn(snap_id)
                        res = {"ok": raw_res} if isinstance(raw_res, bool) else (raw_res if isinstance(raw_res, dict) else {"ok": bool(raw_res), "result": str(raw_res)})
                        self._send_json(200 if res.get("ok") else 400, res)
                    except Exception as exc:
                        self._send_json(500, {"ok": False, "error": str(exc)})
                    return

                if route == "/api/save-settings":
                    if not dash.settings_save_fn:
                        self._send_json(501, {"ok": False, "error": "Settings API not configured"})
                        return
                    try:
                        res = dash.settings_save_fn(parsed)
                        self._send_json(200 if res.get("ok") else 400, res)
                    except Exception as exc:
                        self._send_json(500, {"ok": False, "error": str(exc)})
                    return

                if route == "/api/test-provider":
                    if not dash.test_provider_fn:
                        self._send_json(501, {"ok": False, "error": "Provider test API not configured"})
                        return
                    provider = str(parsed.get("provider", "")).strip().lower()
                    api_key = str(parsed.get("api_key", "")).strip()
                    if not provider:
                        self._send_json(400, {"ok": False, "error": "Missing provider"})
                        return
                    try:
                        res = dash.test_provider_fn(provider, api_key)
                        self._send_json(200, res)
                    except Exception as exc:
                        self._send_json(500, {"ok": False, "error": str(exc)})
                    return

                if route == "/api/voice-toggle":
                    if not dash.voice_toggle_fn:
                        self._send_json(501, {"ok": False, "error": "Voice toggle API not configured"})
                        return
                    try:
                        if "enabled" in parsed:
                            try:
                                res = dash.voice_toggle_fn(bool(parsed["enabled"]))
                            except TypeError:
                                res = dash.voice_toggle_fn()
                        else:
                            res = dash.voice_toggle_fn()
                        self._send_json(200 if res.get("ok", True) else 400, res)
                    except Exception as exc:
                        self._send_json(500, {"ok": False, "error": str(exc)})
                    return

                if route == "/api/hud-toggle":
                    if not dash.hud_toggle_fn:
                        self._send_json(501, {"ok": False, "error": "Orb toggle API not configured"})
                        return
                    try:
                        if "enabled" in parsed:
                            try:
                                res = dash.hud_toggle_fn(bool(parsed["enabled"]))
                            except TypeError:
                                res = dash.hud_toggle_fn()
                        else:
                            res = dash.hud_toggle_fn()
                        self._send_json(200 if res.get("ok", True) else 400, res)
                    except Exception as exc:
                        self._send_json(500, {"ok": False, "error": str(exc)})
                    return

                if route == "/api/chat":
                    if not dash.chat_fn:
                        self._send_json(501, {"ok": False, "error": "Chat API not configured"})
                        return
                    message = str(parsed.get("message", "")).strip()
                    if not message:
                        self._send_json(400, {"ok": False, "error": "Empty message"})
                        return
                    try:
                        reply = str(dash.chat_fn(message) or "")
                        self._send_json(200, {"ok": True, "reply": reply})
                    except Exception as exc:
                        self._send_json(500, {"ok": False, "error": str(exc)})
                    return

                if route == "/api/quit":
                    if not dash.quit_fn:
                        self._send_json(501, {"ok": False, "error": "Quit API not configured"})
                        return
                    self._send_json(200, {"ok": True})
                    threading.Thread(target=dash.quit_fn, daemon=True).start()
                    return

                if route == "/api/prune-memory":
                    if not dash.memory_prune_fn:
                        self._send_json(501, {"ok": False, "error": "Memory prune API not configured"})
                        return
                    try:
                        res = dash.memory_prune_fn()
                        self._send_json(200 if res.get("ok", True) else 400, res)
                    except Exception as exc:
                        self._send_json(500, {"ok": False, "error": str(exc)})
                    return

                if route == "/api/routine-delete":
                    if not dash.routine_delete_fn:
                        self._send_json(501, {"ok": False, "error": "Routine delete API not configured"})
                        return
                    rid = parsed.get("id", "")
                    if rid in ("", None):
                        self._send_json(400, {"ok": False, "error": "Missing routine id"})
                        return
                    try:
                        res = dash.routine_delete_fn(rid)
                        self._send_json(200 if res.get("ok") else 400, res)
                    except Exception as exc:
                        self._send_json(500, {"ok": False, "error": str(exc)})
                    return

                if route == "/api/test-voice":
                    if not dash.test_voice_fn:
                        self._send_json(501, {"ok": False, "error": "Voice test API not configured"})
                        return
                    try:
                        res = dash.test_voice_fn()
                        self._send_json(200 if res.get("ok", True) else 400, res)
                    except Exception as exc:
                        self._send_json(500, {"ok": False, "error": str(exc)})
                    return

                if route == "/api/check-update":
                    if not dash.update_check_fn:
                        self._send_json(501, {"ok": False, "error": "Update check API not configured"})
                        return
                    try:
                        res = dash.update_check_fn()
                        self._send_json(200, res)
                    except Exception as exc:
                        self._send_json(500, {"ok": False, "error": str(exc)})
                    return

        try:
            self._server = _DaemonHTTPServer((self.host, self.port), Handler)
            self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
            self._thread.start()
            if open_browser:
                from core.desktop_window import open_native_app_window
                open_native_app_window(self.url)
            return True
        except OSError:
            return False

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)
            self._thread = None
