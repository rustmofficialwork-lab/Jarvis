"""Universal MCP (Model Context Protocol) JSON-RPC 2.0 stdio bridge."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Dict, List, Optional


class MCPBridge:
    """Reads data/mcp_servers.json and calls stdio MCP servers via JSON-RPC 2.0."""

    def __init__(self, config_path: Path):
        self.config_path = Path(config_path)

    def load_servers(self) -> Dict[str, Dict[str, object]]:
        if not self.config_path.exists():
            return {}
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
            servers = raw.get("servers", {}) if isinstance(raw, dict) else {}
            return servers if isinstance(servers, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def list_enabled_servers(self) -> List[str]:
        return [name for name, cfg in self.load_servers().items() if isinstance(cfg, dict) and cfg.get("enabled")]

    def call_stdio_tool(
        self,
        server_name: str,
        tool_name: str,
        arguments: Optional[Dict[str, object]] = None,
        timeout: int = 20,
    ) -> Dict[str, object]:
        servers = self.load_servers()
        cfg = servers.get(server_name)
        if not cfg or not cfg.get("enabled"):
            return {"ok": False, "error": f"MCP server '{server_name}' is not enabled."}
        command = str(cfg.get("command", "")).strip()
        args = [str(a) for a in (cfg.get("args") or [])]
        if not command:
            return {"ok": False, "error": "Missing MCP server command."}

        init_req = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "JARVIS-v4", "version": "4.0.2"},
                },
            }
        )
        tool_req = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": tool_name, "arguments": arguments or {}},
            }
        )
        raw_env = cfg.get("env")
        proc_env = None
        if isinstance(raw_env, dict) and raw_env:
            proc_env = {**os.environ, **{str(k): str(v) for k, v in raw_env.items()}}
        try:
            proc = subprocess.run(
                [command, *args],
                input=f"{init_req}\n{tool_req}\n",
                capture_output=True,
                text=True,
                timeout=timeout,
                env=proc_env,
                check=False,
            )
            responses = []
            for line in proc.stdout.splitlines():
                line = line.strip()
                if line.startswith("{"):
                    try:
                        responses.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
            tool_resp = next((r for r in responses if r.get("id") == 2), None)
            if tool_resp and "result" in tool_resp:
                return {"ok": True, "result": tool_resp["result"]}
            if tool_resp and "error" in tool_resp:
                return {"ok": False, "error": str(tool_resp["error"])}
            return {"ok": False, "error": proc.stderr.strip() or "No JSON-RPC tool response received"}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
