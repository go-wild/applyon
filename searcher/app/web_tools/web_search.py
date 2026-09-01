from __future__ import annotations

import json
import os
import re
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


def _parse_exa_payload(raw: Any, backend: str) -> list[dict[str, Any]]:
    rows = raw.get("results", raw.get("items", [])) if isinstance(raw, dict) else raw
    if isinstance(rows, list) and rows:
        return [_normalize_item(row, backend) for row in rows if isinstance(row, dict)]
    content = raw.get("content", []) if isinstance(raw, dict) else []
    text = "\n".join(str(item.get("text") or "") for item in content if isinstance(item, dict))
    parsed: list[dict[str, Any]] = []
    for block in re.split(r"(?=Title:\s*)", text):
        title = re.search(r"Title:\s*(.+)", block)
        url = re.search(r"URL:\s*(https?://\S+)", block)
        if not title or not url:
            continue
        highlights = re.search(r"Highlights:\s*(.*?)(?=\n\s*---\s*|\Z)", block, re.S)
        parsed.append(_normalize_item({"title": title.group(1).strip(), "url": url.group(1).strip(),
                                       "snippet": (highlights.group(1).strip() if highlights else block)[:1200],
                                       "relevance": len(parsed) + 1}, backend))
    return parsed


def _query_with_filters(query: str, filters: dict[str, Any] | None) -> str:
    parts = [str(query or "").strip()]
    filters = filters or {}
    if filters.get("remote_only"):
        parts.append("remote")
    locations = filters.get("geography") or filters.get("locations") or []
    if locations:
        parts.append("(" + " OR ".join(str(item) for item in locations[:3]) + ")")
    if filters.get("salary_min") is not None:
        parts.append(f"salary {filters['salary_min']}")
    languages = filters.get("language") or filters.get("languages") or []
    if languages:
        parts.append("(" + " OR ".join(str(item) for item in languages[:2]) + ")")
    return " ".join(item for item in parts if item)


class ExaMcpBackend:
    name = "exa_mcp"
    capabilities = frozenset({"web_search"})

    def health(self) -> tuple[str, str]:
        check = exa_health()
        return check.status, check.message

    def execute(self, tool: str, **kwargs: Any) -> ToolResult:
        if tool != "web_search":
            return ToolResult(tool, "UNAVAILABLE", error="Exa backend does not support this tool")
        check_status, check_message = self.health()
        if check_status != "ready":
            return ToolResult(tool, "UNAVAILABLE", error=check_message)
        command = shlex.split(os.environ.get("EXA_MCP_COMMAND", "mcporter"))
        server = os.environ.get("EXA_MCP_SERVER", "exa")
        configured_tool = os.environ.get("EXA_MCP_TOOL", "web_search_exa")
        target = configured_tool if configured_tool.startswith("http") else f"{server}.{configured_tool}"
        command += ["call", target, "--args", json.dumps({"query": _query_with_filters(kwargs.get("query", ""), kwargs.get("filters")), "numResults": kwargs.get("limit", 10)}, ensure_ascii=False), "--output", "json"]
        try:
            completed = subprocess.run(command, capture_output=True, text=True,
                                       timeout=float(os.environ.get("SEARCH_WEB_TIMEOUT", "20")), check=False)
            if completed.returncode != 0:
                return ToolResult(tool, "ERROR", error=(completed.stderr or "MCP search failed")[:500])
            raw = json.loads(completed.stdout or "{}")
            return ToolResult(tool, "OK", _parse_exa_payload(raw, self.name))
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
