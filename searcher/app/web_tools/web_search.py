from __future__ import annotations

import json
import os
import shlex
import subprocess
from typing import Any

import httpx

from .health import exa_health
from .interfaces import ToolResult


def _normalize_item(item: dict[str, Any], backend: str) -> dict[str, Any]:
    url = str(item.get("url") or item.get("link") or "").strip()
    return {
        "title": str(item.get("title") or "").strip(),
        "url": url,
        "snippet": str(item.get("snippet") or item.get("text") or item.get("description") or "").strip()[:1200],
        "backend": backend,
        "source": str(item.get("source") or backend),
        "relevance": item.get("relevance") if item.get("relevance") is not None else item.get("score"),
        "company": item.get("company"),
        "domain": item.get("domain"),
    }


class ExaMcpBackend:
    name = "exa_mcp"
    capabilities = frozenset({"web_search"})

    def health(self) -> tuple[str, str]:
        check = exa_health()
        return check.status, check.message

    def execute(self, tool: str, **kwargs: Any) -> ToolResult:
        if tool != "web_search":
            return ToolResult(tool, "UNAVAILABLE", error="Exa backend does not support this tool")
        check = exa_health()
        if check.status != "ready":
            return ToolResult(tool, "UNAVAILABLE", error=check.message)
        command = shlex.split(os.environ.get("EXA_MCP_COMMAND", "mcporter"))
        command += ["call", os.environ.get("EXA_MCP_TOOL", "exa.web_search"), "--json"]
        payload = json.dumps({"query": kwargs.get("query", ""), "filters": kwargs.get("filters") or {}}, ensure_ascii=False)
        try:
            completed = subprocess.run(command + [payload], capture_output=True, text=True,
                                       timeout=float(os.environ.get("SEARCH_WEB_TIMEOUT", "20")), check=False)
            if completed.returncode != 0:
                return ToolResult(tool, "ERROR", error=(completed.stderr or "MCP search failed")[:500])
            raw = json.loads(completed.stdout or "{}")
            rows = raw.get("results", raw.get("items", raw if isinstance(raw, list) else []))
            return ToolResult(tool, "OK", [_normalize_item(row, self.name) for row in rows if isinstance(row, dict)])
        except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
            return ToolResult(tool, "ERROR", error=f"{type(exc).__name__}: {exc}")


class ConfiguredSearchBackend:
    name = "configured_search"
    capabilities = frozenset({"web_search"})

    def health(self) -> tuple[str, str]:
        return ("ready", "Configured search endpoint") if os.environ.get("WEB_SEARCH_FALLBACK_URL") else ("disabled", "No fallback search endpoint")

    def execute(self, tool: str, **kwargs: Any) -> ToolResult:
        endpoint = os.environ.get("WEB_SEARCH_FALLBACK_URL")
        if not endpoint:
            return ToolResult(tool, "UNAVAILABLE", error="No fallback search endpoint configured")
        try:
            with httpx.Client(timeout=float(os.environ.get("SEARCH_WEB_TIMEOUT", "20")), follow_redirects=True, max_redirects=3) as client:
                response = client.post(endpoint, json={"query": kwargs.get("query", ""), "filters": kwargs.get("filters") or {}})
                response.raise_for_status()
                raw = response.json()
            rows = raw.get("results", raw.get("items", raw if isinstance(raw, list) else []))
            return ToolResult(tool, "OK", [_normalize_item(row, self.name) for row in rows if isinstance(row, dict)])
        except (httpx.HTTPError, ValueError) as exc:
            return ToolResult(tool, "ERROR", error=f"{type(exc).__name__}: {exc}")
