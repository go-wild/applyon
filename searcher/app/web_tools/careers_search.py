from __future__ import annotations

from typing import Any, Callable
from urllib.parse import urlsplit

from .interfaces import ToolResult


ATS_HOST_MARKERS = {
    "greenhouse": "greenhouse",
    "lever": "lever",
    "ashby": "ashby",
    "workable": "workable",
    "smartrecruiters": "smartrecruiters",
}


def detect_ats(url: str) -> str | None:
    host = urlsplit(str(url or "")).netloc.lower()
    for marker, name in ATS_HOST_MARKERS.items():
        if marker in host:
            return name
    return None


def search_company_careers(company_or_domain: str, discover: Callable[[str], ToolResult], fetch_adapter: Callable[[str, str], list[dict[str, Any]]]) -> ToolResult:
    discovered = discover(company_or_domain)
    jobs: list[dict[str, Any]] = []
    pages = discovered.items or [{"url": company_or_domain}]
    for page in pages[:10]:
        url = str(page.get("url") or "")
        ats = detect_ats(url)
        if not ats:
            continue
        try:
            jobs.extend(fetch_adapter(ats, url))
        except Exception:
            continue
    return ToolResult("search_company_careers", "OK" if jobs else "EMPTY", jobs[:50], {"company_or_domain": company_or_domain, "pages_checked": len(pages)})
