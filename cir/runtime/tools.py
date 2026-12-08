"""Tool registry with read/write categories."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from cir.errors import ToolNotFound


@dataclass
class ToolSpec:
    name: str
    fn: Callable[[dict[str, Any]], Any]
    category: str = "read"
    description: str = ""


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, name: str, fn: Callable[[dict[str, Any]], Any], category: str = "read", description: str = "") -> None:
        if category not in {"read", "write"}:
            raise ValueError(f"tool category must be 'read' or 'write', got {category!r}")
        if name in self._tools:
            raise ValueError(f"tool already registered: {name}")
        self._tools[name] = ToolSpec(name=name, fn=fn, category=category, description=description)

    def unregister(self, name: str) -> None:
        self._tools.pop(name, None)

    def get(self, name: str) -> ToolSpec:
        try:
            return self._tools[name]
        except KeyError as exc:
            raise ToolNotFound(f"tool not registered: {name}") from exc

    def names(self) -> list[str]:
        return sorted(self._tools)

    def category(self, name: str) -> str:
        return self.get(name).category
