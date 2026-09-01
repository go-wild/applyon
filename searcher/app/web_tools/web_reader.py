from __future__ import annotations

import ipaddress
import os
import socket
from urllib.parse import urlsplit
from typing import Any

import httpx

from .interfaces import ToolResult


def validate_public_url(url: str) -> str:
    parsed = urlsplit(str(url or "").strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Only public http/https URLs are allowed")
    host = parsed.hostname.lower().rstrip(".")
    if host in {"localhost", "host.docker.internal"} or host.endswith((".local", ".internal")):
        raise ValueError("Private host is not allowed")
    try:
        addresses = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ValueError("Host cannot be resolved") from exc
    for address in {item[4][0] for item in addresses}:
        ip = ipaddress.ip_address(address)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise ValueError("Private host is not allowed")
    return parsed.geturl()


class JinaReaderBackend:
    name = "jina"
    capabilities = frozenset({"read_web_page"})

    def health(self) -> tuple[str, str]:
        enabled = os.environ.get("SEARCH_JINA_ENABLED", "true").lower() in {"1", "true", "yes"}
        return ("ready", "Jina Reader") if enabled else ("disabled", "Jina Reader is disabled")

    def execute(self, tool: str, **kwargs: Any) -> ToolResult:
        if tool != "read_web_page":
            return ToolResult(tool, "UNAVAILABLE", error="Jina backend does not support this tool")
        if self.health()[0] != "ready":
            return ToolResult(tool, "UNAVAILABLE", error="Jina Reader is disabled")
        try:
            url = validate_public_url(str(kwargs.get("url") or ""))
            endpoint = f"https://r.jina.ai/{url}"
            max_bytes = int(os.environ.get("SEARCH_WEB_MAX_BYTES", "5000000"))
            with httpx.Client(timeout=float(os.environ.get("SEARCH_WEB_TIMEOUT", "20")), follow_redirects=True, max_redirects=3, headers={"User-Agent": "ApplyOn/1.0", "Accept": "text/plain"}) as client:
                response = client.get(endpoint)
                response.raise_for_status()
                text = response.text[:max_bytes]
            lowered = text.lower()
            if any(marker in lowered for marker in ("captcha", "verify you are human", "sign in to continue", "paywall")):
                return ToolResult(tool, "BLOCKED", error="Page requires login, payment or anti-bot verification")
            return ToolResult(tool, "OK", metadata={"url": url, "text": text[:12000], "content_length": len(text)})
        except Exception as exc:  # backend failures are isolated from the run
            return ToolResult(tool, "ERROR", error=f"{type(exc).__name__}: {exc}")
