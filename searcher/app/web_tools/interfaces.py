from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class ToolResult:
    """Compact, serializable result returned to the planner."""

    tool: str
    status: str
    items: list[dict[str, Any]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    error: str | None = None

    def compact(self) -> dict[str, Any]:
        return {
            "tool": self.tool,
            "status": self.status,
            "items": self.items[:10],
            "metadata": self.metadata,
            "error": self.error,
        }


class WebToolBackend(Protocol):
    name: str
    capabilities: frozenset[str]

    def health(self) -> tuple[str, str]: ...

    def execute(self, tool: str, **kwargs: Any) -> ToolResult: ...
