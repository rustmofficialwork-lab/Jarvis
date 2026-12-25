"""Token-authenticated HTTP bridge for multi-device control (phone / LAN shortcuts)."""
from __future__ import annotations

import hmac
import json
import os
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_WIN_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


class _DaemonHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
from pathlib import Path
from typing import Callable, Dict, Optional
from urllib.parse import urlsplit

from core.safety import is_path_within


def _safe_filename(raw: str) -> Optional[str]:
    s = str(raw or "").strip()
    if not s or "/" in s or "\\" in s or ":" in s or s in {".", ".."} or any(ord(ch) < 32 for ch in s):
        return None
    name = Path(s).name.strip()
    if not name or name in {".", ".."}:
        return None
    if name.split(".", 1)[0].upper() in _WIN_RESERVED:
        return None
    return name


class DeviceBridgeServer:
    def __init__(
        self,
        host: str,
        port: int,
        inbox_dir: Path,
        command_handler: Callable[[str], str],
        token: str = "",
    ):
        self.host = host
        self.port = port
        self.inbox_dir = Path(inbox_dir).resolve()
        self.inbox_dir.mkdir(parents=True, exist_ok=True)
        self.command_handler = command_handler
        self.token_path: Optional[Path] = None
        if token:
            self.token = token
        else:
            self.token_path = self.inbox_dir.parent / "device_bridge.token"
            self.token = self._load_or_create_token(self.token_path)
        self._server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    @staticmethod
    def _load_or_create_token(token_path: Path) -> str:
        try:
            if token_path.exists():
                existing = token_path.read_text(encoding="utf-8").strip()
                if existing:
                    return existing
        except OSError:
            pass
        generated = secrets.token_urlsafe(24)
        try:
            token_path.parent.mkdir(parents=True, exist_ok=True)
            token_path.write_text(generated, encoding="utf-8")
            if os.name != "nt":
                os.chmod(token_path, 0o600)
        except OSError:
            pass
        return generated

    @property
    def bound_port(self) -> int:
        if self._server:
            return int(self._server.server_address[1])
        return self.port

    @property
    def url(self) -> str:
        display_host = "127.0.0.1" if self.host == "0.0.0.0" else self.host
        return f"http://{display_host}:{self.bound_port}"

    def start(self) -> bool:
        if self._server:
            return True
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:  # noqa: A002
                return

            def _auth_ok(self) -> bool:
                hdr = self.headers.get("Authorization", "")
                if not hdr.startswith("Bearer "):
                    return False
                supplied = hdr[7:].strip()
                return hmac.compare_digest(supplied, bridge.token)

            def _send(self, code: int, payload: Dict[str, object]) -> None:
                data = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:  # noqa: N802
                route = urlsplit(self.path).path
                if route == "/ping":
                    self._send(200, {"ok": True, "service": "jarvis-device-bridge"})
                    return
                if not self._auth_ok():
                    self._send(401, {"ok": False, "error": "Unauthorized"})
                    return
                if route == "/inbox":
                    bridge.inbox_dir.mkdir(parents=True, exist_ok=True)
                    files = sorted(p.name for p in bridge.inbox_dir.iterdir() if p.is_file())
                    self._send(200, {"ok": True, "files": files})
                    return
                self._send(404, {"ok": False, "error": "Not found"})

            def do_POST(self) -> None:  # noqa: N802
                route = urlsplit(self.path).path
                if not self._auth_ok():
                    self._send(401, {"ok": False, "error": "Unauthorized"})
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    self._send(400, {"ok": False, "error": "Invalid Content-Length"})
                    return
                if length <= 0 or length > 2_000_000:
                    self._send(400, {"ok": False, "error": "Invalid payload size"})
                    return
                raw = self.rfile.read(length)
                try:
                    body = json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    self._send(400, {"ok": False, "error": "Invalid JSON"})
                    return
                if not isinstance(body, dict):
                    self._send(400, {"ok": False, "error": "JSON object required"})
                    return
                if route == "/command":
                    text = str(body.get("command", "")).strip()
                    if not text:
                        self._send(400, {"ok": False, "error": "Empty command"})
                        return
                    try:
                        reply = bridge.command_handler(text)
                        self._send(200, {"ok": True, "reply": reply})
                    except Exception as exc:
                        self._send(500, {"ok": False, "error": str(exc)})
                    return
                if route == "/transfer":
                    raw_fname = body.get("filename", "note.txt")
                    if not isinstance(raw_fname, str):
                        self._send(400, {"ok": False, "error": "Invalid filename"})
                        return
                    name = _safe_filename(raw_fname)
                    if not name:
                        self._send(400, {"ok": False, "error": "Unsafe or invalid filename"})
                        return
                    dest = (bridge.inbox_dir / name).resolve()
                    if not is_path_within(dest, bridge.inbox_dir):
                        self._send(400, {"ok": False, "error": "Path traversal blocked"})
                        return
                    bridge.inbox_dir.mkdir(parents=True, exist_ok=True)
                    content = str(body.get("content", ""))
                    dest.write_text(content, encoding="utf-8")
                    self._send(200, {"ok": True, "saved": name})
                    return
                self._send(404, {"ok": False, "error": "Not found"})

        try:
            self._server = _DaemonHTTPServer((self.host, self.port), Handler)
            self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
            self._thread.start()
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
