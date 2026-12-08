"""Intent DSL data model."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Constraint:
    """A hard environment requirement declared by the intent."""

    key: str
    op: str
    value: str
    fact_type: str = "env_baseline"

    @property
    def requirement(self) -> str:
        from cir.versioning import normalize_range

        return normalize_range(self.op, self.value)

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "op": self.op,
            "value": self.value,
            "fact_type": self.fact_type,
        }


@dataclass(frozen=True)
class ProbeSpec:
    """Read-only environment probes requested by the intent."""

    mode: str
    commands: tuple[str, ...]
    files: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {"mode": self.mode, "commands": list(self.commands), "files": list(self.files)}


@dataclass
class Intent:
    """A validated Coding Intent document."""

    api_version: str
    intent_id: str
    goal: str
    constraints: list[Constraint]
    probes: ProbeSpec
    allowed_actions: dict[str, list[str]]
    verification: dict[str, Any] = field(default_factory=dict)
    routing: dict[str, Any] = field(default_factory=dict)
    memory: dict[str, Any] = field(default_factory=dict)
    llm_intent: dict[str, Any] = field(default_factory=dict)
    scenario_hint: str = "auto"
    raw: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "api_version": self.api_version,
            "intent_id": self.intent_id,
            "goal": self.goal,
            "constraints": [c.to_dict() for c in self.constraints],
            "env_probes": self.probes.to_dict(),
            "allowed_actions": self.allowed_actions,
            "verification": self.verification,
            "routing": self.routing,
            "memory": self.memory,
            "llm_intent": self.llm_intent,
        }
