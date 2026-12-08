"""A2A task envelope used for cross-process intent delegation.

CIR does not implement a scheduling protocol. The envelope carries the A2A
task lifecycle so a Harness AgentManager can route in-process, or an A2A
transport can route across deployment boundaries.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from cir.routing.routes import RouteTable, RoutingPlan


class TaskState(str, Enum):
    SUBMITTED = "submitted"
    WORKING = "working"
    COMPLETED = "completed"
    FAILED = "failed"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class A2ATask:
    intent_id: str
    task_id: str = field(default_factory=lambda: f"a2a-{uuid.uuid4().hex[:12]}")
    state: TaskState = TaskState.SUBMITTED
    assigned_agent: str | None = None
    artifacts: list[dict[str, Any]] = field(default_factory=list)
    history: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.history:
            self.history.append({"state": self.state.value, "at": _now(), "note": "created"})

    def transition(self, state: TaskState, note: str = "") -> "A2ATask":
        self.state = state
        self.history.append({"state": state.value, "at": _now(), "note": note})
        return self

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "intent_id": self.intent_id,
            "state": self.state.value,
            "assigned_agent": self.assigned_agent,
            "artifacts": list(self.artifacts),
            "history": list(self.history),
        }


class A2ARouter:
    def __init__(self, route_table: RouteTable) -> None:
        self.route_table = route_table
        self.tasks: dict[str, A2ATask] = {}

    def build_plan(self, scenario: str) -> RoutingPlan:
        return self.route_table.plan(scenario)

    def create_task(self, intent_id: str) -> A2ATask:
        task = A2ATask(intent_id=intent_id)
        self.tasks[task.task_id] = task
        return task

    def delegate(self, task: A2ATask, agent: str, artifact: dict[str, Any] | None = None) -> A2ATask:
        task.assigned_agent = agent
        if artifact is not None:
            task.artifacts.append({"producer": "CIR", "artifact": artifact, "at": _now()})
        return task.transition(TaskState.WORKING, f"delegated to {agent}")

    def complete(self, task: A2ATask, artifact: dict[str, Any] | None = None) -> A2ATask:
        if artifact is not None:
            task.artifacts.append({"producer": task.assigned_agent or "unknown", "artifact": artifact, "at": _now()})
        return task.transition(TaskState.COMPLETED, "artifact returned")

    def fail(self, task: A2ATask, reason: str) -> A2ATask:
        return task.transition(TaskState.FAILED, reason)
