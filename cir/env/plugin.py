"""EnvProbe as a mountable plugin with reversible side effects."""

from __future__ import annotations

from typing import Any

from cir.env.snapshot import EnvSnapshot, build_snapshot
from cir.intent.model import ProbeSpec


class _ProbeConnection:
    """Stands in for a pooled connection opened by a probe plugin."""

    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


class EnvProbePlugin:
    """Registers the read-only probe tool and cleans up every side effect."""

    name = "env_probe"

    def __init__(self, runner: Any, spec: ProbeSpec, store: Any, session_id: str, ttl_seconds: int = 3600) -> None:
        self.runner = runner
        self.spec = spec
        self.store = store
        self.session_id = session_id
        self.ttl_seconds = ttl_seconds
        self.key = f"env:{session_id}:snapshot"
        self.snapshot: EnvSnapshot | None = None
        self.connection: _ProbeConnection | None = None

    def mount(self, runtime: Any, scope: Any) -> None:
        runtime.register_tool(
            "env_probe",
            self._probe,
            category="read",
            description="Collect a read-only environment snapshot",
        )
        scope.effect(lambda: runtime.unregister_tool("env_probe"), label="unregister env_probe tool")
        scope.effect(lambda: self.store.delete(self.key), label="delete env snapshot key")
        self.connection = _ProbeConnection()
        scope.effect(self.connection.close, label="close probe connection")

    def _probe(self, args: dict[str, Any] | None = None) -> dict[str, Any]:
        snapshot = build_snapshot(self.runner, self.spec, self.session_id)
        self.snapshot = snapshot
        self.store.set(self.key, snapshot.to_dict(), ttl=self.ttl_seconds)
        return snapshot.to_dict()

    def unmount(self, runtime: Any, scope: Any) -> None:
        scope.dispose()
