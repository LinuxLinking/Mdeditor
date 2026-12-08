"""Declarative routing table: roles, plans and handoffs (no scheduling code)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass
class DelegationStep:
    agent: str
    mode: str = "sequential"
    artifact: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"agent": self.agent, "mode": self.mode, "artifact": self.artifact}


@dataclass
class RoutingPlan:
    scenario: str
    mode: str = "sequential"
    steps: list[DelegationStep] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "scenario": self.scenario,
            "mode": self.mode,
            "steps": [step.to_dict() for step in self.steps],
        }


@dataclass
class Handoff:
    source: str
    on: str
    target: str
    mode: str
    artifact: str = ""


class RouteTable:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        payload = yaml.safe_load(self.path.read_text(encoding="utf-8")) or {}
        self.version = str(payload.get("version", "cir-routes/v1"))
        self.roles = {role["name"]: role for role in payload.get("roles", [])}
        self._plans = payload.get("plans", {})
        self.handoffs = [
            Handoff(
                source=item["from"],
                on=item["on"],
                target=item["to"],
                mode=item.get("mode", "in_process"),
                artifact=item.get("artifact", ""),
            )
            for item in payload.get("handoffs", [])
        ]

    def plan(self, scenario: str) -> RoutingPlan:
        payload = self._plans.get(scenario) or self._plans.get("complex_task") or {}
        steps = [
            DelegationStep(
                agent=step["agent"] if isinstance(step, dict) else str(step),
                mode=payload.get("mode", "sequential"),
                artifact=step.get("artifact", "") if isinstance(step, dict) else "",
            )
            for step in payload.get("steps", [])
        ]
        return RoutingPlan(scenario=scenario, mode=payload.get("mode", "sequential"), steps=steps)

    def handoff(self, source: str, event: str) -> Handoff | None:
        for handoff in self.handoffs:
            if handoff.source == source and handoff.on == event:
                return handoff
        return None
