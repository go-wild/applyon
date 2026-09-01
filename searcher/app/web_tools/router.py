from __future__ import annotations

import time
from typing import Any

from .company_discovery import discover_company
from .careers_search import search_company_careers
from .interfaces import ToolResult
from .registry import ToolRegistry


class ToolRouter:
    """Bounded backend selection with small retry budget and failure isolation."""

    def __init__(self, registry: ToolRegistry, *, max_results: int = 10, retries: int = 1):
        self.registry = registry
        self.max_results = max(1, max_results)
        self.retries = max(0, retries)
        self.calls = 0

    def call(self, tool: str, **kwargs: Any) -> ToolResult:
        self.calls += 1
        backends = self.registry.for_tool(tool)
        last: ToolResult | None = None
        for backend in backends:
            try:
                status, _ = backend.health()
            except Exception:
                continue
            if status not in {"ready", "ok"}:
                continue
            for attempt in range(self.retries + 1):
                started = time.monotonic()
                try:
                    result = backend.execute(tool, **kwargs)
                except Exception as exc:  # individual backend must not kill a run
                    result = ToolResult(tool, "ERROR", error=f"{type(exc).__name__}: {exc}")
                result.metadata.setdefault("backend", backend.name)
                result.metadata["latency_ms"] = round((time.monotonic() - started) * 1000)
                result.metadata["retry_number"] = attempt
                last = result
                if result.status in {"OK", "EMPTY", "BLOCKED"}:
                    result.items = result.items[: self.max_results]
                    return result
            
        return last or ToolResult(tool, "UNAVAILABLE", error=f"No healthy backend for {tool}")

    def web_search(self, query: str, filters: dict[str, Any] | None = None) -> ToolResult:
        return self.call("web_search", query=query, filters=filters or {})

    def read_web_page(self, url: str) -> ToolResult:
        return self.call("read_web_page", url=url)

    def discover_company(self, query: str) -> ToolResult:
        return discover_company(query, lambda q, f=None: self.web_search(q, f))

    def search_company_careers(self, company_or_domain: str, fetch_adapter: Any) -> ToolResult:
        return search_company_careers(company_or_domain, self.discover_company, fetch_adapter)

    def available_tools(self) -> set[str]:
        """Return tools with at least one healthy backend."""
        available: set[str] = set()
        for backend in self.registry.backends():
            try:
                status, _ = backend.health()
            except Exception:
                continue
            if status in {"ready", "ok"}:
                available.update(backend.capabilities)
        return available
