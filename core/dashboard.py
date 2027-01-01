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
        chat_fn: Optional[Callable[[str], str]] = None,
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
        self.chat_fn = chat_fn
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
            "voice_stt_provider": "auto",
            "voice_barge_in_enabled": True,
            "voice_allow_online_stt": False,
            "voice_auto_start": False,
            "hud_enabled": True,
                    "proactive_enabled": True,
                "browser_auto_install": False,
            "auto_backup": True,
        }

    def _render_html(self) -> str:
        data = self.snapshot_fn()
        settings = self._safe_settings(data)
        esc_json = html.escape(json.dumps(data, indent=2, default=str))
        skills = data.get("skills", [])
        snaps = data.get("snapshots", [])
        mem = data.get("memory", {})
        usage = data.get("usage", {})
        bench = data.get("benchmark", {})
        providers_status = data.get("providers", {}) if isinstance(data.get("providers"), dict) else {}
        voice_info = data.get("voice", {}) if isinstance(data.get("voice"), dict) else {}
        v_on = bool(voice_info.get("enabled", False))
        v_state = html.escape(str(voice_info.get("state", "disabled")).upper())
        v_backend = html.escape(str(voice_info.get("stt_backend", "auto")))
        v_heard = html.escape(str(voice_info.get("last_heard", "") or "—"))
        v_reply = html.escape(str(voice_info.get("last_reply", "") or "—"))
        v_badge_cls = "badge ok" if v_on else "badge"
        v_btn_lbl = "Turn Mic OFF" if v_on else "Turn Mic ON"
        cfg_version = html.escape(str(settings.get("version") or (data.get("config", {}) or {}).get("version", "")))
        has_settings_api = self.settings_save_fn is not None

        snap_rows = "".join(
            f"<tr><td>{html.escape(str(s.get('id','')))}</td>"
            f"<td>{html.escape(str(s.get('label','')))}</td>"
            f"<td><button class='btn-sm' data-id=\"{html.escape(str(s.get('id','')), quote=True)}\" onclick=\"rollback(this.dataset.id)\">Rollback</button></td></tr>"
            for s in snaps[:15]
        ) or "<tr><td colspan='3' class='muted'>No snapshots yet</td></tr>"

        skill_pills = "".join(
            f"<span class='pill'>{html.escape(str(sk.get('name','')))}</span>" for sk in skills
        ) or "<span class='muted'>None</span>"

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
                <input type="password" id="key-{pid}" placeholder="{html.escape(placeholder, quote=True)}" autocomplete="off" />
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
        cur_stt = str(settings.get("voice_stt_provider", "auto"))
        cur_followup = int(float(settings.get("voice_follow_up_sec", 10) or 10))

        def _toggle_row(field_id: str, label: str, desc: str) -> str:
            checked = "checked" if bool(settings.get(field_id, False)) else ""
            return f"""
            <label class="toggle-item">
              <div>
                <div class="toggle-title">{html.escape(label)}</div>
                <div class="muted small">{html.escape(desc)}</div>
              </div>
              <input type="checkbox" id="opt-{field_id}" {checked} />
            </label>"""

        toggles_html = "".join([
            _toggle_row("voice_barge_in_enabled", "Barge-in (Interrupt)", "Stop speaking instantly when you talk"),
            _toggle_row("voice_auto_start", "Auto-Start Mic", "Start listening automatically on launch"),
            _toggle_row("voice_allow_online_stt", "Online STT Fallback", "Use online speech recognition when offline model is absent"),
            _toggle_row("hud_enabled", "Floating Bot HUD", "Show the Obsidian Glass Bot on desktop"),
            _toggle_row("proactive_enabled", "Proactive Alerts", "Timed reminders & system alerts"),
        ])

        settings_disabled_note = "" if has_settings_api else "<div class='notice'>Settings save API is not attached in this standalone instance.</div>"

        return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>JARVIS Control Center & Dashboard</title>
<style>
  :root {{
    --bg: #050b14;
    --surface: #0b1524;
    --surface-2: #0f1d31;
    --border: rgba(56, 189, 248, 0.22);
    --border-strong: rgba(0, 217, 255, 0.5);
    --text: #e6f4ff;
    --muted: #8aa3bf;
    --cyan: #00d9ff;
    --accent: #0ea5e9;
    --green: #34d399;
    --red: #fb7185;
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin:0; font-family:'Segoe UI',system-ui,-apple-system,sans-serif; background:radial-gradient(circle at top right, #0a2038 0%, var(--bg) 48%); color:var(--text); min-height:100vh; padding:24px 28px 40px; }}
  .wrap {{ max-width:1180px; margin:0 auto; }}
  header {{ display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:14px; margin-bottom:20px; }}
  .brand {{ display:flex; align-items:center; gap:14px; }}
  .brand-avatar {{ width:52px; height:52px; border-radius:50%; border:1.5px solid var(--border-strong); box-shadow:0 0 18px rgba(0,217,255,.28); background:#010203; object-fit:cover; }}
  .brand h1 {{ margin:0; font-size:1.5rem; letter-spacing:.03em; color:var(--cyan); display:flex; align-items:center; gap:8px; }}
  .live-dot {{ width:9px; height:9px; border-radius:50%; background:#475569; display:inline-block; }}
  .live-dot.on {{ background:#00ffb8; box-shadow:0 0 10px #00ffb8; }}
  .card {{ backdrop-filter:blur(10px); }}
  .sub {{ color:var(--muted); font-size:.86rem; margin-top:4px; }}
  .tabs {{ display:flex; gap:8px; flex-wrap:wrap; border-bottom:1px solid var(--border); padding-bottom:12px; margin-bottom:22px; }}
  .tab {{ background:var(--surface); color:var(--muted); border:1px solid var(--border); border-radius:10px; padding:9px 16px; font-size:.88rem; font-weight:600; cursor:pointer; transition:all .15s; }}
  .tab:hover {{ color:var(--text); border-color:var(--border-strong); }}
  .tab.active {{ background:linear-gradient(135deg, rgba(0,217,255,.18), rgba(14,165,233,.28)); color:#fff; border-color:var(--cyan); }}
  .panel {{ display:none; }}
  .panel.active {{ display:block; }}
  .grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(300px,1fr)); gap:16px; }}
  .card {{ background:var(--surface); border:1px solid var(--border); border-radius:14px; padding:18px; }}
  .card h2 {{ font-size:.98rem; color:#7dd3fc; margin:0 0 12px; }}
  .card h3 {{ font-size:.96rem; color:var(--text); margin:0 0 2px; }}
  .row-between {{ display:flex; align-items:center; justify-content:space-between; gap:10px; }}
  .pill {{ display:inline-block; background:var(--surface-2); border:1px solid var(--border-strong); color:#bae6fd; padding:4px 10px; border-radius:999px; font-size:.8rem; margin:3px 4px 3px 0; }}
  .badge {{ font-size:.73rem; font-weight:600; padding:3px 9px; border-radius:999px; background:#162436; color:var(--muted); border:1px solid #263b54; white-space:nowrap; }}
  .badge.ok {{ background:rgba(52,211,153,.14); color:var(--green); border-color:rgba(52,211,153,.4); }}
  .badge.err {{ background:rgba(251,113,133,.14); color:var(--red); border-color:rgba(251,113,133,.4); }}
  .muted {{ color:var(--muted); }}
  .small {{ font-size:.82rem; }}
  .key-row {{ display:flex; gap:8px; margin-top:12px; }}
  input[type=password], input[type=text], select {{
    width:100%; background:#060e1a; border:1px solid var(--border); color:var(--text);
    border-radius:8px; padding:9px 11px; font-size:.88rem; outline:none;
  }}
  input:focus, select:focus {{ border-color:var(--cyan); }}
  button {{ background:var(--accent); color:#fff; border:none; border-radius:8px; padding:8px 14px; font-size:.84rem; font-weight:600; cursor:pointer; }}
  button:hover {{ filter:brightness(1.1); }}
  .btn-sm {{ padding:6px 12px; font-size:.8rem; }}
  .btn-ghost {{ background:#112238; color:#cfe9ff; border:1px solid var(--border); padding:6px 11px; font-size:.8rem; }}
  .btn-group {{ display:flex; gap:6px; }}
  .field {{ margin-bottom:14px; }}
  .field label {{ display:block; font-size:.84rem; color:#9bd8ff; margin-bottom:6px; font-weight:600; }}
  .toggle-grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(270px,1fr)); gap:10px; }}
  .toggle-item {{ display:flex; align-items:center; justify-content:space-between; gap:12px; background:var(--surface-2); border:1px solid var(--border); border-radius:10px; padding:11px 13px; cursor:pointer; }}
  .toggle-title {{ font-size:.87rem; font-weight:600; color:var(--text); }}
  .toggle-item input[type=checkbox] {{ width:18px; height:18px; accent-color:var(--cyan); cursor:pointer; }}
  table {{ width:100%; border-collapse:collapse; font-size:.85rem; }}
  td,th {{ text-align:left; padding:8px 6px; border-bottom:1px solid #16263b; }}
  pre {{ background:#030810; padding:12px; border-radius:10px; border:1px solid var(--border); overflow:auto; max-height:360px; font-size:.78rem; color:#93c5fd; margin:0; }}
  pre::-webkit-scrollbar {{ height:8px; width:8px; }}
  pre::-webkit-scrollbar-track {{ background:#040914; }}
  pre::-webkit-scrollbar-thumb {{ background:#1e3a5f; border-radius:6px; }}
  pre::-webkit-scrollbar-thumb:hover {{ background:#0ea5e9; }}
  .notice {{ background:rgba(251,191,36,.12); border:1px solid rgba(251,191,36,.35); color:#fde68a; padding:10px 14px; border-radius:10px; font-size:.84rem; margin-bottom:14px; }}
  .toast {{ position:fixed; bottom:20px; right:20px; background:#0d233a; border:1px solid var(--cyan); color:#fff; padding:11px 16px; border-radius:10px; font-size:.86rem; box-shadow:0 8px 30px rgba(0,0,0,.45); display:none; z-index:99; }}
  ul {{ margin:0; padding-left:18px; font-size:.85rem; line-height:1.6; }}
  .stat-line {{ display:flex; justify-content:space-between; padding:6px 0; border-bottom:1px solid rgba(255,255,255,.05); font-size:.88rem; }}
  .stat-line:last-child {{ border-bottom:none; }}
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
        <div class="sub">Windows Desktop Edition · v{cfg_version} · Cloud API Mode</div>
      </div>
    </div>
    <div class="btn-group"><button type="button" class="btn-ghost" onclick="location.reload()">Refresh Status</button><button type="button" class="btn-ghost" style="border-color:rgba(251,113,133,.4);color:#fecdd3;" onclick="quitJarvis()">Quit</button></div>
  </header>

  <nav class="tabs">
    <button type="button" class="tab active" onclick="showTab('overview', this)">Home</button>
    <button type="button" class="tab" onclick="showTab('apis', this)">API Keys</button>
    <button type="button" class="tab" onclick="showTab('voice', this)">Voice & Controls</button>
  </nav>

  {settings_disabled_note}

  <section id="panel-overview" class="panel active">
    <div class="card" style="margin-bottom:16px; border-color:var(--border-strong);">
      <div class="row-between" style="flex-wrap:wrap; gap:10px; margin-bottom:10px;">
        <h2 style="margin:0;">JARVIS Command & Chat</h2>
        <div class="btn-group" style="flex-wrap:wrap;">
          <button type="button" class="btn-ghost" onclick="sendQuickCmd('morning briefing')">Morning Briefing</button>
          <button type="button" class="btn-ghost" onclick="sendQuickCmd('work mode')">Work Mode</button>
          <button type="button" class="btn-ghost" onclick="sendQuickCmd('focus mode')">Focus Mode</button>
          <button type="button" class="btn-ghost" onclick="sendQuickCmd('full report')">Full Report</button>
          <button type="button" class="btn-ghost" onclick="sendQuickCmd('/todos')">Todos</button>
        </div>
      </div>
      <div id="chat-log" style="max-height:220px; overflow-y:auto; background:#050b14; border:1px solid rgba(56,189,248,.18); border-radius:10px; padding:12px; margin-bottom:10px; font-size:.92rem; line-height:1.45;">
        <div class="muted small">JARVIS online. Type a message in English, Hindi, or Hinglish — or use voice via the Floating Orb.</div>
      </div>
      <div class="key-row" style="margin-top:0;">
        <input type="text" id="chat-input" placeholder="Ask JARVIS anything or run a command..." autocomplete="off" onkeydown="if(event.key==='Enter') sendChat()" />
        <button type="button" class="btn-sm" id="btn-chat-send" onclick="sendChat()">Send</button>
      </div>
    </div>
    <div class="card" style="margin-bottom:16px; border-color:var(--border-strong);">
      <div class="row-between" style="flex-wrap:wrap; gap:10px;">
        <div style="display:flex; align-items:center; gap:10px;">
          <h2 style="margin:0;">Live Voice & Activity</h2>
          <span class="{v_badge_cls}" id="live-voice-badge">{v_state}</span>
          <span class="muted small" id="live-voice-backend">STT: {v_backend}</span>
        </div>
        <div class="btn-group" style="align-items:center;">
          <label class="small muted" style="display:flex; align-items:center; gap:5px; cursor:pointer;">
            <input type="checkbox" id="auto-refresh-chk" checked style="accent-color:var(--cyan);" /> Auto-refresh (3s)
          </label>
          <button type="button" class="btn-sm" id="btn-mic-toggle" onclick="toggleMic()">{v_btn_lbl}</button>
        </div>
      </div>
      <div class="grid" style="margin-top:12px;">
        <div><span class="muted small">Last Heard</span><div id="live-last-heard" style="margin-top:3px; font-size:.9rem;">{v_heard}</div></div>
        <div><span class="muted small">Last Reply</span><div id="live-last-reply" style="margin-top:3px; font-size:.9rem; color:#bae6fd;">{v_reply}</div></div>
      </div>
    </div>
    <div class="grid">
      <div class="card">
        <h2>Quick Summary</h2>
        <div class="stat-line"><span class="muted">Active voice</span><b>{html.escape(current_voice)}</b></div>
        <div class="stat-line"><span class="muted">API calls</span><b>{usage.get('total_calls',0)}</b></div>
        <div class="stat-line"><span class="muted">Est. cost</span><b>${usage.get('estimated_cost_usd',0.0)}</b></div>
      </div>
      <div class="card">
        <div class="row-between">
          <h2 style="margin:0;">Memory</h2>
          <button type="button" class="btn-ghost" onclick="pruneMemory()">Clean Old</button>
        </div>
        <div style="margin-top:10px;">
          <div class="stat-line"><span class="muted">Saved prefs</span><b>{mem.get('long_term_items',0)}</b></div>
          <div class="stat-line"><span class="muted">Recent turns</span><b>{mem.get('short_term_turns',0)}</b></div>
          <div class="stat-line"><span class="muted">Episodes</span><b>{mem.get('episodic_items',0)}</b></div>
        </div>
      </div>
    </div>
  </section>

  <section id="panel-apis" class="panel">
    <div class="grid">{providers_html}</div>
    <div style="margin-top:16px; display:flex; justify-content:flex-end; gap:10px;">
      <button type="button" onclick="saveAllKeys()">Save All Entered Keys</button>
    </div>
  </section>

  <section id="panel-voice" class="panel">
    <div class="card" style="margin-bottom:16px;">
      <h2>Voice & Language</h2>
      <div class="grid">
        <div class="field">
          <label for="opt-tts_voice">Speaking Voice (Male Natural)</label>
          <select id="opt-tts_voice">{voice_opts}</select>
        </div>
        <div class="field">
          <label for="opt-voice_wake_word">Wake Word</label>
          <input type="text" id="opt-voice_wake_word" value="{html.escape(str(settings.get('voice_wake_word', 'hey jarvis')))}" />
        </div>
        <div class="field">
          <label for="opt-voice_follow_up_sec">Follow-up Listening Window</label>
          <select id="opt-voice_follow_up_sec">
            <option value="0" {'selected' if cur_followup==0 else ''}>0s (Wake word every time)</option>
            <option value="5" {'selected' if cur_followup==5 else ''}>5s</option>
            <option value="8" {'selected' if cur_followup==8 else ''}>8s</option>
            <option value="10" {'selected' if cur_followup==10 else ''}>10s (Recommended)</option>
            <option value="15" {'selected' if cur_followup==15 else ''}>15s</option>
            <option value="20" {'selected' if cur_followup==20 else ''}>20s</option>
          </select>
        </div>
        <div class="field">
          <label for="opt-voice_language_mode">Language Mode</label>
          <select id="opt-voice_language_mode">
            <option value="hinglish" {'selected' if cur_lang=='hinglish' else ''}>Hinglish (Auto Hindi + English)</option>
            <option value="en" {'selected' if cur_lang=='en' else ''}>English</option>
            <option value="hi" {'selected' if cur_lang=='hi' else ''}>Hindi</option>
          </select>
        </div>
        <div class="field">
          <label for="opt-voice_stt_provider">Speech-to-Text Engine</label>
          <select id="opt-voice_stt_provider">
            <option value="auto" {'selected' if cur_stt=='auto' else ''}>Auto (Best Available)</option>
            <option value="groq_whisper" {'selected' if cur_stt=='groq_whisper' else ''}>Groq Whisper API (Recommended)</option>
            <option value="google" {'selected' if cur_stt=='google' else ''}>Online Speech Recognition</option>
          </select>
        </div>
      </div>
    </div>
    <div class="card">
      <h2>Automation & System Controls</h2>
      <div class="toggle-grid">{toggles_html}</div>
      <div style="margin-top:16px; display:flex; justify-content:flex-end;">
        <button type="button" onclick="savePreferences()">Save Voice & Controls</button>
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
  window._tTimer = setTimeout(() => el.style.display = 'none', 3200);
}}

function showTab(name, btn) {{
  document.querySelectorAll('.panel').forEach(p => p.classList.remove('active'));
  document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
  document.getElementById('panel-' + name).classList.add('active');
  btn.classList.add('active');
}}

function toggleKey(pid, btn) {{
  const inp = document.getElementById('key-' + pid);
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
  const masked = (out && out.settings && out.settings.masked_keys && out.settings.masked_keys[pid]) || '';
  if (inp) {{
    inp.value = '';
    inp.placeholder = masked
      ? ('Saved (' + masked + ') — paste new key to replace')
      : 'Saved — paste new key to replace';
  }}
  const b = document.getElementById('badge-' + pid);
  if (b) {{ b.textContent = 'Configured'; b.className = 'badge ok'; }}
  const st = document.getElementById('status-' + pid);
  if (st) {{ st.textContent = masked ? ('Saved (' + masked + ')') : 'Saved'; }}
}}

async function saveSingleKey(pid) {{
  const inp = document.getElementById('key-' + pid);
  const val = inp ? inp.value.trim() : '';
  if (!val) {{ toast('Enter an API key for ' + pid + ' first.', false); return; }}
  const {{ out }} = await apiPost('/api/save-settings', {{ keys: {{ [pid]: val }} }});
  if (out.ok) {{
    applySavedKeyUI(pid, out);
    toast(pid.toUpperCase() + ' key saved securely.');
    if (typeof refreshLiveStatus === 'function') refreshLiveStatus();
  }} else {{
    toast('Failed: ' + (out.error || 'unknown'), false);
  }}
}}

async function saveAllKeys() {{
  const keys = {{}};
  PROVIDER_IDS.forEach(pid => {{
    const v = document.getElementById('key-' + pid).value.trim();
    if (v) keys[pid] = v;
  }});
  if (!Object.keys(keys).length) {{ toast('No new keys entered.', false); return; }}
  const {{ out }} = await apiPost('/api/save-settings', {{ keys }});
  if (out.ok) {{
    Object.keys(keys).forEach(pid => applySavedKeyUI(pid, out));
    toast('Saved ' + Object.keys(keys).length + ' API key(s) securely.');
    if (typeof refreshLiveStatus === 'function') refreshLiveStatus();
  }} else {{
    toast('Save failed: ' + (out.error || 'unknown'), false);
  }}
}}

async function testProvider(pid) {{
  const st = document.getElementById('status-' + pid);
  const b = document.getElementById('badge-' + pid);
  st.textContent = 'Checking…';
  const key = document.getElementById('key-' + pid).value.trim();
  const {{ out }} = await apiPost('/api/test-provider', {{ provider: pid, api_key: key }});
  st.textContent = out.detail || (out.ok ? 'API key verified' : 'Failed');
  b.textContent = out.ok ? 'Active' : 'Inactive';
  b.className = out.ok ? 'badge ok' : 'badge err';
  toast(pid.toUpperCase() + ': ' + st.textContent, !!out.ok);
}}

async function savePreferences() {{
  const prefs = {{
    tts_voice: document.getElementById('opt-tts_voice').value,
    voice_wake_word: document.getElementById('opt-voice_wake_word').value.trim(),
    voice_follow_up_sec: document.getElementById('opt-voice_follow_up_sec').value,
    voice_language_mode: document.getElementById('opt-voice_language_mode').value,
    voice_stt_provider: document.getElementById('opt-voice_stt_provider').value,
  }};
  const boolIds = [
    'voice_barge_in_enabled','voice_auto_start','voice_allow_online_stt',
    'hud_enabled','proactive_enabled',
    'auto_backup','browser_auto_install'
  ];
  boolIds.forEach(id => {{
    const el = document.getElementById('opt-' + id);
    if (el) prefs[id] = el.checked;
  }});
  const {{ out }} = await apiPost('/api/save-settings', {{ prefs }});
  toast(out.ok ? 'Voice & Controls saved live.' : ('Save failed: ' + (out.error || 'unknown')), !!out.ok);
}}

async function quitJarvis() {{
  if (!window.confirm('Close JARVIS now?')) return;
  await apiPost('/api/quit', {{}});
  toast('JARVIS is shutting down…');
}}

async function sendQuickCmd(cmd) {{
  const inp = document.getElementById('chat-input');
  if (inp) inp.value = cmd;
  return sendChat();
}}

async function sendChat() {{
  const inp = document.getElementById('chat-input');
  const log = document.getElementById('chat-log');
  const btn = document.getElementById('btn-chat-send');
  const msg = inp ? inp.value.trim() : '';
  if (!msg) return;
  inp.value = '';
  if (btn) btn.disabled = true;
  if (log) {{
    const u = document.createElement('div');
    u.style.marginBottom = '6px';
    u.innerHTML = '<strong style="color:#67e8f9;">You:</strong> ' + msg.replace(/</g,'&lt;');
    log.appendChild(u);
    log.scrollTop = log.scrollHeight;
  }}
  const {{ out }} = await apiPost('/api/chat', {{ message: msg }});
  if (btn) btn.disabled = false;
  if (log) {{
    const a = document.createElement('div');
    a.style.marginBottom = '10px';
    a.style.color = out.ok ? '#e2f7ff' : '#fda4af';
    const text = String(out.reply || out.error || 'No response').replace(/</g,'&lt;').replace(/\n/g,'<br>');
    a.innerHTML = '<strong style="color:#38bdf8;">JARVIS:</strong> ' + text;
    log.appendChild(a);
    log.scrollTop = log.scrollHeight;
  }}
  if (typeof refreshLiveStatus === 'function') refreshLiveStatus();
}}

async function toggleMic() {{
  const btn = document.getElementById('btn-mic-toggle');
  if (btn) btn.disabled = true;
  const {{ out }} = await apiPost('/api/voice-toggle', {{}});
  if (btn) btn.disabled = false;
  if (out.ok) {{
    toast(out.enabled ? 'Mic ON — sun raha hoon!' : 'Mic OFF.');
    refreshLiveStatus();
  }} else {{
    toast('Mic toggle failed: ' + (out.error || 'unavailable'), false);
  }}
}}

async function refreshLiveStatus() {{
  try {{
    const res = await fetch('/api/status');
    if (!res.ok) return;
    const data = await res.json();
    const v = data.voice || {{}};
    const badge = document.getElementById('live-voice-badge');
    const backend = document.getElementById('live-voice-backend');
    const btn = document.getElementById('btn-mic-toggle');
    const heard = document.getElementById('live-last-heard');
    const reply = document.getElementById('live-last-reply');
    if (badge) {{
      badge.textContent = (v.state || 'disabled').toUpperCase();
      badge.className = v.enabled ? 'badge ok' : 'badge';
    }}
    const hdrDot = document.getElementById('hdr-live-dot');
    if (hdrDot) hdrDot.className = v.enabled ? 'live-dot on' : 'live-dot';
    if (backend) backend.textContent = 'STT: ' + (v.stt_backend || 'auto');
    if (btn) btn.textContent = v.enabled ? 'Turn Mic OFF' : 'Turn Mic ON';
    if (heard) heard.textContent = v.last_heard || '—';
    if (reply) reply.textContent = v.last_reply || '—';
  }} catch (_e) {{}}
}}

setInterval(() => {{
  const chk = document.getElementById('auto-refresh-chk');
  const panel = document.getElementById('panel-overview');
  if (chk && chk.checked && panel && panel.classList.contains('active')) refreshLiveStatus();
}}, 3000);

async function pruneMemory() {{
  const {{ out }} = await apiPost('/api/prune-memory', {{}});
  if (out.ok) {{
    toast('Expired memory pruned.');
    setTimeout(() => location.reload(), 800);
  }} else {{
    toast('Prune failed: ' + (out.error || 'unavailable'), false);
  }}
}}

async function rollback(id) {{
  if (!window.confirm('Restore this snapshot? Existing files may be overwritten or removed.')) return;
  const {{ out }} = await apiPost('/api/rollback', {{ id }});
  alert(out.ok ? 'Rolled back: ' + id : 'Failed: ' + (out.error || 'unknown'));
  location.reload();
}}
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
                if route not in {"/api/rollback", "/api/save-settings", "/api/test-provider", "/api/prune-memory", "/api/quit", "/api/voice-toggle", "/api/chat"}:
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
                        res = dash.voice_toggle_fn()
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
