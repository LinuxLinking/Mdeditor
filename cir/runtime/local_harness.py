"""Local reference implementation of ``RuntimePort``.

This file is deliberately domain-free: it only knows tools, hooks, reversible
effect scopes and checkpoints. Anything about coding environments, versions or
experience graphs must stay outside the kernel, which is what keeps a real
harness adapter a drop-in replacement.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from cir.errors import CheckpointNotFound
from cir.runtime.effects import EffectRegistry, EffectScope
from cir.runtime.hooks import HookBus
from cir.runtime.port import Checkpoint, Plugin, ToolResult
from cir.runtime.tools import ToolRegistry


class LocalHarness:
    """Small agent-harness stand-in with plugin lifecycle and rollback."""

    def __init__(self, workspace: str | Path) -> None:
        self.workspace = Path(workspace)
        self.tools = ToolRegistry()
        self.hooks = HookBus()
        self.effects = EffectRegistry()
        self.trace: list[dict[str, Any]] = []
        self._plugins: dict[str, Plugin] = {}
        self._checkpoints: dict[str, Checkpoint] = {}
        self._seq = 0
        self._checkpoint_seq = 0

    # -- observability -----------------------------------------------------
    def emit(self, event: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        self._seq += 1
        record = {"seq": self._seq, "event": event, "payload": payload or {}}
        self.trace.append(record)
        self.hooks.emit(event, payload or {})
        return record

    # -- extension points --------------------------------------------------
    def register_hook(self, event: str, listener: Callable[[dict[str, Any]], Any]) -> None:
        self.hooks.on(event, listener)

    def register_tool(self, name: str, fn: Callable[[dict[str, Any]], Any], category: str = "read", description: str = "") -> None:
        self.tools.register(name, fn, category=category, description=description)

    def unregister_tool(self, name: str) -> None:
        self.tools.unregister(name)

    def invoke_tool(self, name: str, args: dict[str, Any] | None = None) -> ToolResult:
        spec = self.tools.get(name)
        self.emit("tool_called", {"tool": name, "args": args or {}, "category": spec.category})
        try:
            self.hooks.emit(
                "before_tool",
                {"tool": name, "args": args or {}, "category": spec.category},
            )
            output = spec.fn(args or {})
            result = ToolResult(ok=True, output=output, tool=name, category=spec.category)
        except Exception as exc:
            result = ToolResult(
                ok=False,
                error=f"{type(exc).__name__}: {exc}",
                tool=name,
                category=spec.category,
            )
        self.emit("tool_result", {"tool": name, "ok": result.ok, "error": result.error})
        return result

    # -- plugin lifecycle --------------------------------------------------
    def mount_plugin(self, plugin: Plugin) -> None:
        scope = self.effects.open(plugin.name)
        self._plugins[plugin.name] = plugin
        try:
            plugin.mount(self, scope)
        except Exception:
            scope.dispose()
            self.effects.close(plugin.name)
            self._plugins.pop(plugin.name, None)
            raise
        self.emit("plugin_mounted", {"plugin": plugin.name})

    def unmount_plugin(self, name: str) -> None:
        plugin = self._plugins.pop(name, None)
        scope = self.effects.get(name)
        if plugin is not None and scope is not None and not scope.disposed:
            plugin.unmount(self, scope)
        self.effects.close(name)
        self.emit("plugin_unmounted", {"plugin": name})

    def plugin_scope(self, name: str) -> EffectScope | None:
        return self.effects.get(name)

    # -- checkpoints -------------------------------------------------------
    def checkpoint(self, label: str) -> Checkpoint:
        self._checkpoint_seq += 1
        checkpoint = Checkpoint(f"cp-{self._checkpoint_seq}", label, self._seq)
        self._checkpoints[checkpoint.checkpoint_id] = checkpoint
        self.emit("checkpoint_created", {"checkpoint_id": checkpoint.checkpoint_id, "label": label})
        return checkpoint

    def rollback(self, checkpoint_id: str) -> None:
        checkpoint = self._checkpoints.get(checkpoint_id)
        if checkpoint is None:
            raise CheckpointNotFound(f"unknown checkpoint: {checkpoint_id}")
        del self.trace[checkpoint.seq :]
        self._seq = checkpoint.seq
        self.emit("checkpoint_restored", {"checkpoint_id": checkpoint_id})
