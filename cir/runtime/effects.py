"""Reversible side effects.

Mirrors the Cordis ``ctx.effect`` idea at the application layer: every plugin
registers disposers when it mounts, and unmounting runs them in reverse order.
No domain logic belongs here.
"""

from __future__ import annotations

from collections.abc import Callable


class EffectScope:
    """A LIFO collection of disposers owned by one plugin/scope."""

    def __init__(self, name: str) -> None:
        self.name = name
        self._disposers: list[tuple[str, Callable[[], None]]] = []
        self._disposed = False

    @property
    def disposed(self) -> bool:
        return self._disposed

    @property
    def active_count(self) -> int:
        return 0 if self._disposed else len(self._disposers)

    def active_labels(self) -> list[str]:
        return [] if self._disposed else [label for label, _ in self._disposers]

    def effect(self, dispose: Callable[[], None], label: str = "") -> Callable[[], None]:
        """Register a reversible side effect and return the disposer."""
        if self._disposed:
            raise RuntimeError(f"effect scope '{self.name}' is already disposed")
        self._disposers.append((label or getattr(dispose, "__name__", "effect"), dispose))
        return dispose

    def dispose(self) -> None:
        """Run all disposers once, in reverse registration order."""
        if self._disposed:
            return
        self._disposed = True
        errors: list[BaseException] = []
        while self._disposers:
            _, dispose = self._disposers.pop()
            try:
                dispose()
            except Exception as exc:  # keep disposing even if one fails
                errors.append(exc)
        if errors:
            raise RuntimeError(f"failed to dispose {len(errors)} effect(s) in scope '{self.name}'") from errors[0]


class EffectRegistry:
    """Tracks one active scope per plugin name."""

    def __init__(self) -> None:
        self._scopes: dict[str, EffectScope] = {}

    def open(self, name: str) -> EffectScope:
        if name in self._scopes and not self._scopes[name].disposed:
            raise RuntimeError(f"scope '{name}' is already open")
        scope = EffectScope(name)
        self._scopes[name] = scope
        return scope

    def get(self, name: str) -> EffectScope | None:
        return self._scopes.get(name)

    def close(self, name: str) -> None:
        scope = self._scopes.get(name)
        if scope is not None:
            scope.dispose()
            self._scopes.pop(name, None)

    @property
    def active_count(self) -> int:
        return sum(scope.active_count for scope in self._scopes.values())

    def open_scopes(self) -> list[str]:
        return [name for name, scope in self._scopes.items() if not scope.disposed]
