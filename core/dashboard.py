"""Optional zero-dependency local status dashboard on 127.0.0.1:8765."""
from __future__ import annotations

import hmac
import html
import json
import secrets
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class _DaemonHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
from typing import Callable, Dict, Optional
from urllib.parse import urlsplit


class StatusDashboard:
    def __init__(
        self,
        host: str,
        port: int,
        snapshot_fn: Callable[[], Dict[str, object]],
        rollback_fn: Callable[[str], Dict[str, object]],
    ):
        self.host = host
        self.port = port
        self.snapshot_fn = snapshot_fn
        self.rollback_fn = rollback_fn
        self.csrf_token = secrets.token_urlsafe(24)
        self._server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    @property
    def url(self) -> str:
        port = int(self._server.server_address[1]) if self._server else self.port
        display_host = "127.0.0.1" if self.host == "0.0.0.0" else self.host
        return f"http://{display_host}:{port}"

    def _render_html(self) -> str:
        data = self.snapshot_fn()
        esc_json = html.escape(json.dumps(data, indent=2, default=str))
        skills = data.get("skills", [])
        snaps = data.get("snapshots", [])
        heals = data.get("heal_history", [])
        mem = data.get("memory", {})
        usage = data.get("usage", {})
        bench = data.get("benchmark", {})

        snap_rows = "".join(
            f"<tr><td>{html.escape(str(s.get('id','')))}</td>"
            f"<td>{html.escape(str(s.get('label','')))}</td>"
            f"<td><button data-id=\"{html.escape(str(s.get('id','')), quote=True)}\" onclick=\"rollback(this.dataset.id)\">Rollback</button></td></tr>"
            for s in snaps[:10]
        ) or "<tr><td colspan='3'>No snapshots yet</td></tr>"

        skill_pills = "".join(
            f"<span class='pill'>{html.escape(str(sk.get('name','')))}</span>" for sk in skills
        ) or "<span class='muted'>None</span>"

        heal_rows = "".join(
            f"<li>[{html.escape(str(h.get('status','')))}] {html.escape(str(h.get('file','')))} — {html.escape(str(h.get('reason','applied')))}</li>"
            for h in heals[:8]
        ) or "<li class='muted'>No self-heal events yet</li>"

        return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>JARVIS v4 Status Dashboard</title>
<style>
  body {{ margin:0; font-family:system-ui,-apple-system,sans-serif; background:#020617; color:#e2e8f0; padding:28px; }}
  h1 {{ color:#38bdf8; margin-bottom:4px; }}
  .sub {{ color:#94a3b8; margin-bottom:24px; }}
  .grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(290px,1fr)); gap:18px; }}
  .card {{ background:#0f172a; border:1px solid rgba(56,189,248,.25); border-radius:14px; padding:18px; }}
  .card h2 {{ font-size:1rem; color:#7dd3fc; margin-top:0; }}
  .pill {{ display:inline-block; background:#1e293b; border:1px solid #38bdf8; color:#bae6fd; padding:4px 10px; border-radius:999px; font-size:.82rem; margin:3px; }}
  .muted {{ color:#64748b; }}
  table {{ width:100%; border-collapse:collapse; font-size:.85rem; }}
  td,th {{ text-align:left; padding:6px; border-bottom:1px solid #1e293b; }}
  button {{ background:#0ea5e9; color:#fff; border:none; border-radius:6px; padding:4px 10px; cursor:pointer; }}
  pre {{ background:#020617; padding:12px; border-radius:8px; overflow:auto; max-height:260px; font-size:.78rem; color:#93c5fd; }}
</style>
</head>
<body>
  <h1>JARVIS v4 — Live Monitoring Dashboard</h1>
  <div class="sub">Localhost only · Self-Healing · 3-Layer Memory · Time-Machine Rollback</div>
  <div class="grid">
    <section class="card"><h2>Active Skills ({len(skills)})</h2>{skill_pills}</section>
    <section class="card"><h2>Memory Stats</h2>
      <p>Short-term turns: <b>{mem.get('short_term_turns',0)}</b></p>
      <p>Long-term prefs: <b>{mem.get('long_term_items',0)}</b></p>
      <p>Episodic items: <b>{mem.get('episodic_items',0)}</b></p>
      <p>Promoted reflexes: <b>{mem.get('promoted_reflexes',0)}</b></p>
    </section>
    <section class="card"><h2>API Usage & Cost</h2>
      <p>Total calls: <b>{usage.get('total_calls',0)}</b></p>
      <p>Est. cost: <b>${usage.get('estimated_cost_usd',0.0)}</b></p>
      <p>Weak spots: <b>{len(bench.get('weak_spots',[]))}</b></p>
    </section>
    <section class="card"><h2>Self-Heal History</h2><ul>{heal_rows}</ul></section>
  </div>
  <section class="card" style="margin-top:18px;">
    <h2>Time-Machine Snapshots</h2>
    <table><tr><th>ID</th><th>Label</th><th>Action</th></tr>{snap_rows}</table>
  </section>
  <section class="card" style="margin-top:18px;">
    <h2>Raw Telemetry JSON</h2><pre>{esc_json}</pre>
  </section>
<script>
async function rollback(id) {{
  if (!window.confirm('Restore this snapshot? Existing files may be overwritten or removed.')) return;
  const res = await fetch('/api/rollback', {{
    method: 'POST',
    headers: {{ 'Content-Type': 'application/json', 'X-CSRF-Token': '{self.csrf_token}' }},
    body: JSON.stringify({{ id }})
  }});
  const out = await res.json();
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
                if route != "/api/rollback":
                    self.send_response(404)
                    self.end_headers()
                    return
                tok = self.headers.get("X-CSRF-Token", "")
                if not hmac.compare_digest(tok, dash.csrf_token):
                    self.send_response(403)
                    self.end_headers()
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    err = json.dumps({"ok": False, "error": "Invalid Content-Length"}).encode("utf-8")
                    self.send_response(400)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(err)))
                    self.end_headers()
                    self.wfile.write(err)
                    return
                if length <= 0 or length > 65536:
                    err = json.dumps({"ok": False, "error": "Invalid payload size"}).encode("utf-8")
                    self.send_response(400)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(err)))
                    self.end_headers()
                    self.wfile.write(err)
                    return
                raw = self.rfile.read(length)
                try:
                    parsed = json.loads(raw.decode("utf-8"))
                    snap_id = str(parsed.get("id", "")).strip() if isinstance(parsed, dict) else ""
                except (UnicodeDecodeError, json.JSONDecodeError):
                    snap_id = ""
                if not snap_id:
                    res: dict = {"ok": False, "error": "Missing id"}
                    code = 400
                else:
                    try:
                        raw_res = dash.rollback_fn(snap_id)
                        res = {"ok": raw_res} if isinstance(raw_res, bool) else (raw_res if isinstance(raw_res, dict) else {"ok": bool(raw_res), "result": str(raw_res)})
                        code = 200 if res.get("ok") else 400
                    except Exception as exc:
                        res = {"ok": False, "error": str(exc)}
                        code = 500
                body = json.dumps(res, default=str).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        try:
            self._server = _DaemonHTTPServer((self.host, self.port), Handler)
            self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
            self._thread.start()
            if open_browser:
                webbrowser.open(self.url)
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
