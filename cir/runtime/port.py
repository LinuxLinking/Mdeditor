"""Runtime port: the only surface the application layer may depend on.

A production deployment can implement ``RuntimePort`` with DeepSeek Cordis /
orcakit-harness / AgentScope. ``LocalHarness`` is a reference implementation
used by tests and the offline demo; swapping it requires no domain changes.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


@dataclass
class AgentConfig:
    name: str
    role: str = ""
    tools: list[str] = field(default_factory=list)
    rules: list[str] = field(default_factory=list)
    plugins: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "role": self.role,
            "tools": list(self.tools),
            "rules": list(self.rules),
            "plugins": list(self.plugins),
            "metadata": dict(self.metadata),
        }


@dataclass
class ToolResult:
    ok: bool
    output: Any = None
    error: str | None = None
    tool: str = ""
    category: str = "read"

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "output": self.output,
            "error": self.error,
            "tool": self.tool,
            "category": self.category,
        }


@dataclass
class Checkpoint:
    checkpoint_id: str
    label: str
    seq: int


@runtime_checkable
class Plugin(Protocol):
    name: str

    def mount(self, runtime: "RuntimePort", scope: Any) -> None: ...

    def unmount(self, runtime: "RuntimePort", scope: Any) -> None: ...


@runtime_checkable
class RuntimePort(Protocol):
    def register_tool(self, name: str, fn: Callable[[dict[str, Any]], Any], category: str = "read", description: str = "") -> None: ...

    def unregister_tool(self, name: str) -> None: ...

    def invoke_tool(self, name: str, args: dict[str, Any] | None = None) -> ToolResult: ...

    def mount_plugin(self, plugin: Plugin) -> None: ...

    def unmount_plugin(self, name: str) -> None: ...

    def register_hook(self, event: str, listener: Callable[[dict[str, Any]], Any]) -> None: ...

    def emit(self, event: str, payload: dict[str, Any] | None = None) -> None: ...

    def checkpoint(self, label: str) -> Checkpoint: ...

    def rollback(self, checkpoint_id: str) -> None: ...
