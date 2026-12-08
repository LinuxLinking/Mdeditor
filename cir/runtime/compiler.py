"""Compile an Intent into runtime-agnostic agent configuration + plugin mounts."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from cir.intent.classifier import Scenario
from cir.intent.model import Intent
from cir.runtime.port import AgentConfig

_DEFAULT_AGENTS = {
    Scenario.ENV_OP: ["EnvDoctor", "CodeWriter", "TestRunner"],
    Scenario.COMPLEX_TASK: ["EnvDoctor", "CodeWriter", "TestRunner"],
    Scenario.QA: ["CodeWriter"],
}


@dataclass
class CompiledIntent:
    intent_id: str
    scenario: str
    agents: list[AgentConfig] = field(default_factory=list)
    plugin_mounts: list[str] = field(default_factory=list)
    hook_names: list[str] = field(default_factory=list)
    allowed_actions: dict[str, list[str]] = field(default_factory=dict)

    @property
    def primary_agent(self) -> AgentConfig:
        return self.agents[0]

    def to_dict(self) -> dict[str, Any]:
        return {
            "intent_id": self.intent_id,
            "scenario": self.scenario,
            "agents": [agent.to_dict() for agent in self.agents],
            "plugin_mounts": list(self.plugin_mounts),
            "hook_names": list(self.hook_names),
            "allowed_actions": self.allowed_actions,
        }


def compile_intent(intent: Intent, scenario: Scenario, registry: Any | None = None) -> CompiledIntent:
    """Resolve an intent to agent configs and mount instructions.

    No harness code is modified: the result is configuration consumed through
    ``RuntimePort``.
    """
    names = list(intent.routing.get("prefer") or _DEFAULT_AGENTS[scenario])
    agents: list[AgentConfig] = []
    for name in names:
        if registry is not None:
            agents.append(registry.get(name))
        else:
            agents.append(AgentConfig(name=name, role=name))
    plugin_mounts: list[str] = []
    for agent in agents:
        for plugin in agent.plugins:
            if plugin not in plugin_mounts:
                plugin_mounts.append(plugin)
    return CompiledIntent(
        intent_id=intent.intent_id,
        scenario=scenario.value,
        agents=agents,
        plugin_mounts=plugin_mounts,
        hook_names=["conflict_guard"] if intent.constraints else [],
        allowed_actions={group: list(values) for group, values in intent.allowed_actions.items()},
    )
