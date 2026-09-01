from __future__ import annotations

from typing import Any, Callable
from urllib.parse import urlsplit

from .interfaces import ToolResult


def discover_company(query: str, search: Callable[..., ToolResult]) -> ToolResult:
    result = search(f"{query} official careers jobs", {"company_discovery": True})
    items = []
    for item in result.items:
        url = str(item.get("url") or "")
        domain = urlsplit(url).netloc.lower()
        items.append({**item, "domain": item.get("domain") or domain, "kind": "company_or_careers_page"})
    return ToolResult("discover_company", result.status, items[:10], {**result.metadata, "query": query}, result.error)
