"""Minimal synchronous hook bus used by the harness adapter."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any


class HookBus:
    def __init__(self) -> None:
        self._listeners: dict[str, list[Callable[[dict[str, Any]], Any]]] = {}

    def on(self, event: str, listener: Callable[[dict[str, Any]], Any]) -> None:
        self._listeners.setdefault(event, []).append(listener)

    def off(self, event: str, listener: Callable[[dict[str, Any]], Any]) -> None:
        listeners = self._listeners.get(event, [])
        if listener in listeners:
            listeners.remove(listener)

    def emit(self, event: str, payload: dict[str, Any] | None = None) -> list[Any]:
        results: list[Any] = []
        for listener in list(self._listeners.get(event, [])):
            results.append(listener(payload or {}))
        return results

    def count(self, event: str) -> int:
        return len(self._listeners.get(event, []))
