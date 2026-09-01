from __future__ import annotations

from dataclasses import dataclass
import os
import shutil
import json
import shlex
import subprocess


@dataclass(frozen=True)
class BackendHealth:
    name: str
    status: str
    message: str


def exa_health() -> BackendHealth:
    if os.environ.get("SEARCH_EXA_ENABLED", "false").lower() not in {"1", "true", "yes"}:
        return BackendHealth("exa_mcp", "disabled", "Exa/MCP is disabled")
    command = os.environ.get("EXA_MCP_COMMAND", "mcporter")
    command_parts = shlex.split(command)
    if not command_parts or not shutil.which(command_parts[0]):
        return BackendHealth("exa_mcp", "unavailable", "MCP client is not installed")
    try:
        completed = subprocess.run(
            command_parts + ["list", os.environ.get("EXA_MCP_SERVER", "exa"), "--json"],
            capture_output=True, text=True,
            timeout=float(os.environ.get("SEARCH_WEB_HEALTH_TIMEOUT", "10")), check=False,
        )
        if completed.returncode != 0:
            return BackendHealth("exa_mcp", "unavailable", "Exa MCP health probe failed")
        payload = json.loads(completed.stdout or "{}")
        tools = {str(item.get("name")) for item in payload.get("tools", []) if isinstance(item, dict)}
        expected = os.environ.get("EXA_MCP_TOOL", "web_search_exa")
        if expected not in tools:
            return BackendHealth("exa_mcp", "unavailable", "Configured Exa search tool is unavailable")
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError, TypeError):
        return BackendHealth("exa_mcp", "unavailable", "Exa MCP health probe failed")
    return BackendHealth("exa_mcp", "ready", "Exa MCP search tool is available")


def jina_health() -> BackendHealth:
    enabled = os.environ.get("SEARCH_JINA_ENABLED", "true").lower() in {"1", "true", "yes"}
    return BackendHealth("jina", "ready" if enabled else "disabled", "Jina Reader")
