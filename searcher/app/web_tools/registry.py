from __future__ import annotations

from typing import Any

from .interfaces import WebToolBackend


class ToolRegistry:
    """Explicit registry for optional web capabilities."""

    def __init__(self, backends: list[WebToolBackend] | None = None):
        self._backends = {backend.name: backend for backend in (backends or [])}

    def register(self, backend: WebToolBackend) -> None:
        self._backends[backend.name] = backend

    def get(self, name: str) -> WebToolBackend | None:
        return self._backends.get(name)

    def for_tool(self, tool: str) -> list[WebToolBackend]:
        return [backend for backend in self._backends.values() if tool in backend.capabilities]

    def backends(self) -> list[WebToolBackend]:
        return list(self._backends.values())

    def health(self) -> dict[str, dict[str, Any]]:
        result = {}
        for name, backend in self._backends.items():
            try:
                status, message = backend.health()
            except Exception as exc:  # health must never break the search run
                status, message = "error", f"{type(exc).__name__}: {exc}"
            result[name] = {"status": status, "message": message, "capabilities": sorted(backend.capabilities)}
        return result
