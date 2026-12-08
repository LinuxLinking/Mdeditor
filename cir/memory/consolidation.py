"""L2 -> L3 experience consolidation.

A path is consolidated only after it has solved the same conflict fingerprint
in at least two independent tasks and meets at least two of the three PRD
conditions (two solved tasks, success rate >= threshold, verified loop).
Failed paths are kept as negative experience, never deleted.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class Outcome:
    task_id: str
    fingerprint: str
    procedure: str
    success: bool
    verified: bool
    l0_pointer: dict[str, Any] = field(default_factory=dict)
    agent_type: str = "EnvDoctor"
    occurred_at: str = field(default_factory=_now)


class ExperienceConsolidator:
    def __init__(
        self,
        graph: Any,
        min_tasks: int = 2,
        min_success_rate: float = 0.8,
        min_conditions: int = 2,
        clock: Any | None = None,
    ) -> None:
        self.graph = graph
        self.min_tasks = min_tasks
        self.min_success_rate = min_success_rate
        self.min_conditions = min_conditions
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self.outcomes: list[Outcome] = []

    def record(self, outcome: Outcome) -> None:
        self.outcomes.append(outcome)

    def consolidate(self) -> list[dict[str, Any]]:
        groups: dict[tuple[str, str], list[Outcome]] = {}
        for outcome in self.outcomes:
            groups.setdefault((outcome.fingerprint, outcome.procedure), []).append(outcome)

        records: list[dict[str, Any]] = []
        for (fingerprint, procedure), group in groups.items():
            solved_tasks = {item.task_id for item in group if item.success}
            success_rate = sum(1 for item in group if item.success) / len(group)
            verified = any(item.verified for item in group)
            conditions = [
                len(solved_tasks) >= self.min_tasks,
                success_rate >= self.min_success_rate,
                verified,
            ]
            if len(solved_tasks) < self.min_tasks or sum(conditions) < self.min_conditions:
                continue

            requirement_id = self.graph.ensure_requirement(fingerprint)
            resolution_id = self._ensure_resolution(procedure)
            confidence = round(success_rate, 3)
            observed = len(solved_tasks)
            timestamp = self._clock().isoformat()

            existing = [
                edge
                for edge in self.graph.outgoing(requirement_id, "RESOLVED_BY")
                if edge.props.get("procedure") == procedure and edge.props.get("source") == "consolidated"
            ]
            if existing:
                edge = existing[0]
                edge.props.update(
                    {
                        "confidence": confidence,
                        "success_rate": round(success_rate, 3),
                        "observed": observed,
                        "status": "active",
                        "updated_at": timestamp,
                    }
                )
                edge_id = edge.id
                action = "updated"
            else:
                edge_id = self.graph.add_edge(
                    requirement_id,
                    "RESOLVED_BY",
                    resolution_id,
                    {
                        "confidence": confidence,
                        "success_rate": round(success_rate, 3),
                        "observed": observed,
                        "procedure": procedure,
                        "source": "consolidated",
                        "status": "active",
                        "created_at": timestamp,
                    },
                )
                action = "created"

            for outcome in group:
                self._link_episode(outcome, resolution_id)

            superseded: list[str] = []
            for edge in self.graph.outgoing(requirement_id, "RESOLVED_BY"):
                if edge.id == edge_id:
                    continue
                if edge.props.get("source") != "consolidated" or edge.props.get("status") == "superseded":
                    continue
                if edge.props.get("procedure") == procedure:
                    continue
                if float(edge.props.get("confidence", 0.0)) < confidence:
                    self.graph.supersede(edge.id, edge_id, reason=f"higher confidence for {fingerprint}")
                    superseded.append(edge.id)

            records.append(
                {
                    "action": action,
                    "fingerprint": fingerprint,
                    "procedure": procedure,
                    "edge_id": edge_id,
                    "resolution_id": resolution_id,
                    "observed": observed,
                    "success_rate": round(success_rate, 3),
                    "confidence": confidence,
                    "episodes": sorted(solved_tasks),
                    "superseded_edges": superseded,
                }
            )
        return records

    def _ensure_resolution(self, procedure: str) -> str:
        for node in self.graph.nodes_of("Resolution"):
            if node.props.get("procedure") == procedure:
                return node.id
        digest = hashlib.sha1(procedure.encode("utf-8")).hexdigest()[:10]
        return self.graph.add_node("Resolution", {"procedure": procedure}, f"res:consolidated:{digest}")

    def _link_episode(self, outcome: Outcome, resolution_id: str) -> None:
        digest = hashlib.sha1(outcome.procedure.encode("utf-8")).hexdigest()[:8]
        episode_id = f"episode:{outcome.task_id}:{digest}"
        if self.graph.get_node(episode_id) is None:
            self.graph.add_node(
                "Episode",
                {
                    "task_id": outcome.task_id,
                    "agent_type": outcome.agent_type,
                    "l0_pointer": dict(outcome.l0_pointer),
                    "outcome": "solved" if outcome.success else "failed",
                    "verified": outcome.verified,
                    "created_at": outcome.occurred_at,
                },
                episode_id,
            )
        if not any(edge.dst == resolution_id for edge in self.graph.outgoing(episode_id, "LEARNED_PATTERN")):
            self.graph.add_edge(episode_id, "LEARNED_PATTERN", resolution_id, {"created_at": _now()})
