"""Policy-enforced MCP client for JARVIS.

Uses the official MCP Python SDK when installed (stdio + Streamable HTTP).
All tools are disabled unless explicitly enabled and allow-listed in data/mcp_servers.json.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlparse

log = logging.getLogger("jarvis.mcp")

_DEFAULTS = {
    "connect_timeout_sec": 15.0,
    "call_timeout_sec": 30.0,
    "http_read_timeout_sec": 60.0,
    "max_result_bytes": 65536,
    "validate_arguments": True,
    "allow_unlisted_tools": False,
    "protocol_mode": "auto",
    "discovery_retries": 1,
}
_DENIED = {
    "execute_shell", "run_shell", "shell", "terminal", "execute_command",
    "run_command", "powershell", "bash", "cmd", "delete_database",
    "format_disk", "raw_sql_drop",
}


def _expand_env(value: Any) -> Any:
    if isinstance(value, str):
        return os.path.expandvars(value)
    if isinstance(value, list):
        return [_expand_env(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _expand_env(v) for k, v in value.items()}
    return value


def _json_schema_valid(schema: dict, value: dict) -> tuple[bool, str]:
    try:
        import jsonschema
        jsonschema.validate(instance=value, schema=schema)
        return True, ""
    except ImportError:
        # Conservative structural fallback when optional jsonschema is absent.
        required = schema.get("required", [])
        if any(key not in value for key in required):
            return False, "Missing required argument(s)."
        props = schema.get("properties", {})
        for key, item in value.items():
            if key not in props and schema.get("additionalProperties") is False:
                return False, f"Unexpected argument: {key}"
            expected = props.get(key, {}).get("type")
            if expected == "string" and not isinstance(item, str):
                return False, f"Argument {key} must be a string."
            if expected == "integer" and (not isinstance(item, int) or isinstance(item, bool)):
                return False, f"Argument {key} must be an integer."
            if expected == "number" and (not isinstance(item, (int, float)) or isinstance(item, bool)):
                return False, f"Argument {key} must be a number."
            if expected == "boolean" and not isinstance(item, bool):
                return False, f"Argument {key} must be a boolean."
            if expected == "object" and not isinstance(item, dict):
                return False, f"Argument {key} must be an object."
            if expected == "array" and not isinstance(item, list):
                return False, f"Argument {key} must be an array."
        return True, ""
    except Exception as exc:
        return False, f"Argument validation failed: {exc}"


class MCPBridge:
    """Connects to configured MCP servers and exposes allow-listed tool schemas."""

    def __init__(
        self,
        config_path: str | Path,
        enabled: bool = True,
        confirmation_callback: Optional[Callable[[str, str, dict], bool]] = None,
    ) -> None:
        self.config_path = Path(config_path)
        self._env_enabled = bool(enabled)
        self.enabled = bool(enabled)
        self.confirmation_callback = confirmation_callback
        self._lock = threading.RLock()
        self._auth_cache: dict[tuple[str, ...], Any] = {}
        self._last_errors: dict[str, str] = {}
        self._connected: dict[str, str] = {}
        self._load_config()

    def _load_config(self) -> None:
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8")) if self.config_path.exists() else {}
            if not isinstance(raw, dict):
                raw = {}
        except (OSError, json.JSONDecodeError) as exc:
            raw = {}
            self._last_errors["config"] = str(exc)
        self.config = raw
        self.enabled = self._env_enabled and bool(raw.get("enabled", True))
        defaults = raw.get("defaults", {})
        self.defaults = {**_DEFAULTS, **(defaults if isinstance(defaults, dict) else {})}
        servers = raw.get("servers", {})
        self.configs = servers if isinstance(servers, dict) else {}
        self.global_denied = _DENIED | {str(v) for v in (raw.get("global_denied_tools", []) or []) if isinstance(v, str)}

    def reload(self) -> None:
        self._load_config()

    def _server(self, name: str) -> dict:
        cfg = self.configs.get(name)
        if not isinstance(cfg, dict) or not cfg.get("enabled", False):
            raise ValueError(f"MCP server '{name}' is not enabled.")
        return _expand_env(cfg)

    def list_enabled_servers(self) -> List[str]:
        if not self.enabled:
            return []
        return [n for n, c in self.configs.items() if isinstance(c, dict) and c.get("enabled")]

    def _authorized(self, server: str, tool: str, agent_name: str = "default") -> tuple[bool, str]:
        if not self.enabled:
            return False, "MCP is globally disabled."
        cfg = self._server(server)
        if tool in self.global_denied or tool in set(cfg.get("denied_tools", []) or []):
            return False, "Tool is blocked by JARVIS MCP policy."
        allow = set(cfg.get("allowed_tools", []) or [])
        if not allow and not self.defaults.get("allow_unlisted_tools", False):
            return False, "No MCP tools are allow-listed for this server."
        if allow and tool not in allow:
            return False, "Tool is not in this server's allow-list."
        perms = cfg.get("agent_permissions", {})
        if isinstance(perms, dict) and perms:
            permitted = perms.get(agent_name, perms.get("default", []))
            if tool not in set(permitted or []):
                return False, f"Agent '{agent_name}' is not authorized for this tool."
        return True, ""

    def _sdk_available(self) -> bool:
        try:
            from mcp import Client  # noqa: F401
            return True
        except ImportError:
            return False

    @asynccontextmanager
    async def _client(self, server_name: str):
        cfg = self._server(server_name)
        transport = str(cfg.get("transport", "stdio")).lower()
        timeout = float(self.defaults.get("call_timeout_sec", 30.0))
        client_obj = None
        http_client = None
        if not self._sdk_available():
            raise RuntimeError("Official MCP SDK is not installed. Install requirements-optional.txt.")
        from mcp import Client
        if transport == "stdio":
            from mcp import StdioServerParameters
            command = str(cfg.get("command", "")).strip()
            if not command:
                raise ValueError(f"MCP server '{server_name}' has no command.")
            env = cfg.get("env", {})
            env = {str(k): str(v) for k, v in env.items()} if isinstance(env, dict) else {}
            params = StdioServerParameters(
                command=command,
                args=[str(v) for v in (cfg.get("args") or [])],
                env=env or None,
                cwd=str(cfg["cwd"]) if cfg.get("cwd") else None,
            )
            client_obj = Client(params, read_timeout_seconds=timeout, mode=str(self.defaults.get("protocol_mode", "auto")))
            async with client_obj as client:
                yield client
            return
        if transport == "streamable_http":
            url = str(cfg.get("url", "")).strip()
            parsed = urlparse(url)
            if parsed.scheme not in {"https", "http"} or not parsed.netloc:
                raise ValueError("MCP Streamable HTTP URL must be a valid HTTP(S) URL.")
            if parsed.scheme == "http" and not (cfg.get("allow_insecure_http") and parsed.hostname in {"localhost", "127.0.0.1", "::1"}):
                raise ValueError("Insecure HTTP MCP endpoints are blocked; use HTTPS or explicitly allow loopback HTTP.")
            try:
                import httpx2
                from mcp.client.streamable_http import streamable_http_client
            except ImportError as exc:
                raise RuntimeError("MCP Streamable HTTP requires the MCP v2 SDK and httpx2.") from exc
            headers = {str(k): str(v) for k, v in (cfg.get("headers") or {}).items()}
            auth_cfg = cfg.get("auth", {}) if isinstance(cfg.get("auth"), dict) else {}
            auth_type = str(auth_cfg.get("type", "none")).lower()
            auth = None
            if auth_type == "bearer_env":
                token = os.environ.get(str(auth_cfg.get("token_env", "")), "")
                if not token:
                    raise ValueError("MCP bearer token environment variable is missing.")
                headers["Authorization"] = f"Bearer {token}"
            elif auth_type in {"oauth_client_credentials", "oauth_browser"}:
                auth = self._build_oauth_auth(server_name, url, cfg, auth_cfg)
            elif auth_type != "none":
                raise ValueError(f"Unsupported MCP auth type: {auth_type}")
            http_timeout = httpx2.Timeout(
                float(self.defaults.get("connect_timeout_sec", 15.0)),
                read=float(self.defaults.get("http_read_timeout_sec", 60.0)),
            )
            http_client = httpx2.AsyncClient(headers=headers, timeout=http_timeout, auth=auth)
            transport_obj = streamable_http_client(url, http_client=http_client)
            async with http_client:
                async with Client(transport_obj, read_timeout_seconds=timeout, mode=str(self.defaults.get("protocol_mode", "auto"))) as client:
                    yield client
            return
        if transport == "sse":
            url = str(cfg.get("url", "")).strip()
            parsed = urlparse(url)
            if parsed.scheme not in {"https", "http"} or not parsed.netloc:
                raise ValueError("MCP SSE URL must be a valid HTTP(S) URL.")
            if parsed.scheme == "http" and not (cfg.get("allow_insecure_http") and parsed.hostname in {"localhost", "127.0.0.1", "::1"}):
                raise ValueError("Insecure HTTP MCP endpoints are blocked.")
            from mcp.client.sse import sse_client
            headers = {str(k): str(v) for k, v in (cfg.get("headers") or {}).items()}
            auth_cfg = cfg.get("auth", {}) if isinstance(cfg.get("auth"), dict) else {}
            auth_type = str(auth_cfg.get("type", "none")).lower()
            if auth_type == "bearer_env":
                token = os.environ.get(str(auth_cfg.get("token_env", "")), "")
                if not token:
                    raise ValueError("MCP bearer token environment variable is missing.")
                headers["Authorization"] = f"Bearer {token}"
            elif auth_type != "none":
                raise ValueError(f"Auth type '{auth_type}' is not supported for legacy SSE transport.")
            transport_obj = sse_client(url, headers=headers)
            async with Client(transport_obj, read_timeout_seconds=timeout, mode="legacy") as client:
                yield client
            return
        raise ValueError(f"Unsupported MCP transport: {transport}")

    def _build_oauth_auth(self, server_name: str, server_url: str, server_cfg: dict, auth_cfg: dict):
        """Build and reuse an MCP OAuth handler with explicit persistence semantics.

        ClientCredentialsAuth is SDK-managed and memory-only. BrowserAuth uses the
        SDK's encrypted FileOAuthStore and requires an externally protected key.
        """
        auth_type = str(auth_cfg.get("type", "")).lower()
        client_id = client_secret = issuer = encryption_key = ""
        key_env = ""
        if auth_type == "oauth_client_credentials":
            from mcp.client.oauth import ClientCredentialsAuth
            client_id = os.environ.get(str(auth_cfg.get("client_id_env", "")), "")
            client_secret = os.environ.get(str(auth_cfg.get("client_secret_env", "")), "")
            issuer = str(auth_cfg.get("issuer", "")).strip()
            if not client_id or not client_secret or not issuer:
                raise ValueError("OAuth requires client ID, client secret and issuer environment/config values.")
            fingerprint_source = "\0".join((client_id, client_secret, issuer))
        elif auth_type == "oauth_browser":
            from mcp.client.oauth import BrowserAuth, FileOAuthStore
            key_env = str(auth_cfg.get("encryption_key_env", "MCP_OAUTH_STORE_KEY"))
            encryption_key = os.environ.get(key_env, "")
            if len(encryption_key) != 64:
                raise ValueError(
                    f"Encrypted OAuth token storage requires {key_env} to contain a 64-character "
                    "hex key (generate once with secrets.token_hex(32)); it must be kept outside the token-store directory."
                )
            try:
                bytes.fromhex(encryption_key)
            except ValueError as exc:
                raise ValueError(f"{key_env} must be a valid 64-character hexadecimal key.") from exc
            fingerprint_source = encryption_key
        else:
            raise ValueError(f"Unsupported MCP OAuth type: {auth_type}")

        # Include a one-way credential fingerprint so rotation never reuses stale auth.
        fingerprint = hashlib.sha256(fingerprint_source.encode("utf-8")).hexdigest()
        cache_key = (server_name, server_url, auth_type, fingerprint)
        with self._lock:
            cached = self._auth_cache.get(cache_key)
            if cached is not None:
                return cached

        if auth_type == "oauth_client_credentials":
            auth = ClientCredentialsAuth(
                server_url, issuer=issuer, client_id=client_id, client_secret=client_secret,
                scopes=list(auth_cfg.get("scopes") or []),
                allow_insecure_http=bool(server_cfg.get("allow_insecure_http", False)),
            )
        else:
            # Hash the server name so config labels cannot escape the private token directory.
            store_dir = self.config_path.parent / "mcp_oauth_tokens" / hashlib.sha256(
                server_name.encode("utf-8")
            ).hexdigest()[:20]
            store = FileOAuthStore(str(store_dir), encryption_key=encryption_key)
            app_name = str(auth_cfg.get("app_name", "JARVIS")).strip() or "JARVIS"
            auth = BrowserAuth(app_name, store=store)

        with self._lock:
            return self._auth_cache.setdefault(cache_key, auth)

    async def _list_tools_async(self, server_name: str) -> list[dict]:
        async with self._client(server_name) as client:
            result = await client.list_tools()
            tools = []
            for tool in getattr(result, "tools", []) or []:
                tools.append({
                    "name": str(tool.name),
                    "description": str(getattr(tool, "description", "") or ""),
                    "inputSchema": getattr(tool, "input_schema", {}) or {},
                })
            return tools

    async def _call_tool_validated_async(self, server_name: str, tool_name: str, arguments: dict) -> dict:
        async with self._client(server_name) as client:
            listing = await client.list_tools()
            spec = next(
                (item for item in (getattr(listing, "tools", []) or []) if str(item.name) == tool_name),
                None,
            )
            if spec is None:
                return {"ok": False, "error": "Tool is not currently advertised by the MCP server."}
            if self.defaults.get("validate_arguments", True):
                valid, why = _json_schema_valid(
                    getattr(spec, "input_schema", {}) or {"type": "object"}, arguments
                )
                if not valid:
                    return {"ok": False, "error": why}
            result = await client.call_tool(tool_name, arguments)
            payload = {
                "content": [
                    {"type": getattr(item, "type", "text"), "text": getattr(item, "text", "")}
                    for item in (getattr(result, "content", []) or [])
                    if getattr(item, "type", "") == "text"
                ],
                "structuredContent": getattr(result, "structured_content", None),
                "isError": bool(getattr(result, "is_error", False)),
            }
            encoded = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
            max_bytes = int(self.defaults.get("max_result_bytes", 65536))
            if len(encoded) > max_bytes:
                return {"ok": False, "error": f"MCP result exceeded {max_bytes} byte limit."}
            if payload["isError"]:
                return {"ok": False, "error": payload}
            return {"ok": True, "result": payload}

    def _run(self, coro):
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(coro)
        # Synchronous public API can also be called from an async host.
        result: list[Any] = []
        error: list[BaseException] = []
        def runner():
            try:
                result.append(asyncio.run(coro))
            except BaseException as exc:
                error.append(exc)
        thread = threading.Thread(target=runner, daemon=True)
        thread.start()
        thread.join(timeout=float(self.defaults.get("call_timeout_sec", 30.0)) + 5.0)
        if thread.is_alive():
            raise TimeoutError("MCP operation timed out.")
        if error:
            raise error[0]
        return result[0] if result else None

    def _list_tools_with_retry(self, server_name: str) -> list[dict]:
        """Retry idempotent tool discovery; never retry tool execution automatically."""
        attempts = max(1, min(5, int(self.defaults.get("discovery_retries", 1)) + 1))
        last_error: Optional[BaseException] = None
        for attempt in range(attempts):
            try:
                return self._run(self._list_tools_async(server_name))
            except Exception as exc:
                last_error = exc
                if attempt + 1 < attempts:
                    time.sleep(min(0.2 * (attempt + 1), 1.0))
        if last_error is not None:
            raise last_error
        return []

    def get_agent_tool_schemas(self, agent_name: str = "default") -> list[dict]:
        if not self.enabled:
            return []
        schemas = []
        for server_name in self.list_enabled_servers():
            try:
                for tool in self._list_tools_with_retry(server_name):
                    allowed, _ = self._authorized(server_name, tool["name"], agent_name)
                    if not allowed:
                        continue
                    schemas.append({
                        "qualified_name": f"{server_name}::{tool['name']}",
                        "name": tool["name"],
                        "server": server_name,
                        "description": tool["description"][:500],
                        "inputSchema": tool["inputSchema"],
                        "requires_confirmation": tool["name"] in set(
                            self._server(server_name).get("require_confirmation_tools", []) or []
                        ),
                    })
                with self._lock:
                    self._connected[server_name] = "connected"
                    self._last_errors.pop(server_name, None)
            except Exception as exc:
                with self._lock:
                    self._connected[server_name] = "error"
                    self._last_errors[server_name] = str(exc)
                log.warning("MCP discovery failed for %s: %s", server_name, exc)
        return schemas

    def call_tool(
        self,
        qualified_name: str,
        arguments: Optional[dict] = None,
        agent_name: str = "default",
        confirmed: bool = False,
    ) -> dict:
        if not self.enabled:
            return {"ok": False, "error": "MCP is globally disabled."}
        if "::" not in qualified_name:
            return {"ok": False, "error": "Tool name must be server::tool."}
        if arguments is not None and not isinstance(arguments, dict):
            return {"ok": False, "error": "MCP arguments must be a JSON object."}
        server_name, tool_name = qualified_name.split("::", 1)
        try:
            allowed, reason = self._authorized(server_name, tool_name, agent_name)
            if not allowed:
                return {"ok": False, "error": reason}
            cfg = self._server(server_name)
            args = arguments if isinstance(arguments, dict) else {}
            from core.safety import classify_command
            safety = classify_command(qualified_name + " " + json.dumps(args, ensure_ascii=False))
            if not safety.allowed:
                return {"ok": False, "error": "Safety policy blocked this MCP call: " + "; ".join(safety.reasons)}
            needs_confirmation = (
                tool_name in set(cfg.get("require_confirmation_tools", []) or [])
                or safety.risk == "confirm"
            )
            if needs_confirmation and not confirmed and self.confirmation_callback is not None:
                try:
                    confirmed = bool(self.confirmation_callback(server_name, tool_name, args))
                except Exception:
                    log.exception("MCP confirmation callback failed; denying tool execution.")
                    confirmed = False
            if needs_confirmation and not confirmed:
                return {"ok": False, "confirmation_required": True,
                        "error": "This MCP tool or its arguments require explicit confirmation. Re-run with --confirm after reviewing the arguments."}
            result = self._run(self._call_tool_validated_async(server_name, tool_name, args))
            with self._lock:
                self._connected[server_name] = "connected" if result.get("ok") else "error"
                if result.get("ok"):
                    self._last_errors.pop(server_name, None)
                else:
                    self._last_errors[server_name] = str(result.get("error", "MCP tool failed"))
            return result
        except Exception as exc:
            with self._lock:
                self._connected[server_name] = "error"
                self._last_errors[server_name] = str(exc)
            return {"ok": False, "error": str(exc)}

    def call_stdio_tool(
        self, server_name: str, tool_name: str,
        arguments: Optional[Dict[str, object]] = None, timeout: int = 20,
    ) -> Dict[str, object]:
        """Compatibility helper for older stdio servers; new integrations use call_tool()."""
        if not self.enabled:
            return {"ok": False, "error": "MCP is globally disabled."}
        if arguments is not None and not isinstance(arguments, dict):
            return {"ok": False, "error": "MCP arguments must be a JSON object."}
        try:
            allowed, reason = self._authorized(server_name, tool_name, "default")
            if not allowed:
                return {"ok": False, "error": reason}
            cfg = self._server(server_name)
            from core.safety import classify_command
            safety = classify_command(f"{server_name}::{tool_name} " + json.dumps(arguments or {}, ensure_ascii=False))
            if not safety.allowed:
                return {"ok": False, "error": "Safety policy blocked this MCP call: " + "; ".join(safety.reasons)}
            if tool_name in set(cfg.get("require_confirmation_tools", []) or []) or safety.risk == "confirm":
                return {"ok": False, "confirmation_required": True,
                        "error": "This tool requires confirmation; use the policy-controlled call_tool(..., confirmed=True)."}
            if str(cfg.get("transport", "stdio")).lower() != "stdio":
                return {"ok": False, "error": "call_stdio_tool only supports stdio transport."}
            command = str(cfg.get("command", "")).strip()
            if not command:
                return {"ok": False, "error": "Missing MCP server command."}
            args = [str(v) for v in (cfg.get("args") or [])]
            raw_env = cfg.get("env", {})
            proc_env = {**os.environ, **{str(k): str(v) for k, v in raw_env.items()}} if isinstance(raw_env, dict) else None
            init_req = {
                "jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05", "capabilities": {},
                    "clientInfo": {"name": "JARVIS", "version": __import__("config").load_version_info().get("version", "5.5.0")},
                },
            }
            tool_req = {
                "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                "params": {"name": tool_name, "arguments": arguments or {}},
            }
            import subprocess
            proc = subprocess.run(
                [command, *args],
                input=json.dumps(init_req) + "\n" + json.dumps(tool_req) + "\n",
                capture_output=True, text=True, timeout=max(1, int(timeout)),
                env=proc_env, check=False,
            )
            responses = []
            for line in proc.stdout.splitlines():
                try:
                    item = json.loads(line.strip())
                    if isinstance(item, dict):
                        responses.append(item)
                except json.JSONDecodeError:
                    continue
            response = next((item for item in responses if item.get("id") == 2), None)
            if response and "result" in response:
                return {"ok": True, "result": response["result"]}
            if response and "error" in response:
                return {"ok": False, "error": str(response["error"])}
            return {"ok": False, "error": proc.stderr.strip() or "No JSON-RPC tool response received."}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def connect_all(self) -> dict:
        """Probe enabled servers and cache connection diagnostics; no long-lived sessions."""
        for server_name in self.list_enabled_servers():
            try:
                self._list_tools_with_retry(server_name)
                self._connected[server_name] = "connected"
                self._last_errors.pop(server_name, None)
            except Exception as exc:
                self._connected[server_name] = "error"
                self._last_errors[server_name] = str(exc)
        return self.get_status()

    def shutdown(self) -> None:
        """Connections are scoped to each operation and already closed."""
        return None

    def get_status(self) -> dict:
        return {
            "enabled": self.enabled,
            "servers": {
                name: {
                    "enabled": bool(cfg.get("enabled")) if isinstance(cfg, dict) else False,
                    "state": self._connected.get(name, "not_connected"),
                    "error": self._last_errors.get(name, ""),
                    "transport": cfg.get("transport", "stdio") if isinstance(cfg, dict) else "unknown",
                }
                for name, cfg in self.configs.items()
            },
        }

    def format_status(self) -> str:
        return json.dumps(self.get_status(), ensure_ascii=False, indent=2)
