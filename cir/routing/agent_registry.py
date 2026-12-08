"""Load declarative agent definitions."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from cir.runtime.port import AgentConfig


class AgentRegistry:
    """Registry of isolated coding agents defined in YAML."""

    def __init__(self, agents_dir: str | Path) -> None:
        self.agents_dir = Path(agents_dir)
        self._agents: dict[str, AgentConfig] = {}

    def load_all(self) -> dict[str, AgentConfig]:
        if not self.agents_dir.exists():
            return {}
        for path in sorted(self.agents_dir.glob("*.yaml")):
            payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            name = payload.get("name") or path.stem
            self._agents[name] = AgentConfig(
                name=name,
                role=str(payload.get("role", "")),
                tools=list(payload.get("tools") or []),
                rules=list(payload.get("rules") or []),
                plugins=list(payload.get("plugins") or []),
                metadata={
                    "description": payload.get("description", ""),
                    "memory_scope": payload.get("memory_scope", "task"),
                    "source": str(path),
                },
            )
        return dict(self._agents)

    def get(self, name: str) -> AgentConfig:
        if not self._agents:
            self.load_all()
        if name not in self._agents:
            raise KeyError(f"unknown agent '{name}', available: {sorted(self._agents)}")
        return self._agents[name]

    def names(self) -> list[str]:
        if not self._agents:
            self.load_all()
        return sorted(self._agents)


def load_agent_file(path: str | Path) -> AgentConfig:
    payload: dict[str, Any] = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    name = payload.get("name") or Path(path).stem
    return AgentConfig(
        name=name,
        role=str(payload.get("role", "")),
        tools=list(payload.get("tools") or []),
        rules=list(payload.get("rules") or []),
        plugins=list(payload.get("plugins") or []),
        metadata={"description": payload.get("description", "")},
    )
