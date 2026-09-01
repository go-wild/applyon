from __future__ import annotations

from dataclasses import dataclass
import os
import shutil


@dataclass(frozen=True)
class BackendHealth:
    name: str
    status: str
    message: str


def exa_health() -> BackendHealth:
    if os.environ.get("SEARCH_EXA_ENABLED", "false").lower() not in {"1", "true", "yes"}:
        return BackendHealth("exa_mcp", "disabled", "Exa/MCP is disabled")
    command = os.environ.get("EXA_MCP_COMMAND", "mcporter")
    if not shutil.which(command.split()[0]):
        return BackendHealth("exa_mcp", "unavailable", "MCP client is not installed")
    return BackendHealth("exa_mcp", "ready", "MCP client is configured")


def jina_health() -> BackendHealth:
    enabled = os.environ.get("SEARCH_JINA_ENABLED", "true").lower() in {"1", "true", "yes"}
    return BackendHealth("jina", "ready" if enabled else "disabled", "Jina Reader")
