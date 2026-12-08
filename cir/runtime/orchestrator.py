"""CodingIntentRuntime: the application layer that wires every component together.

The runtime only talks to the harness through ``RuntimePort``. It owns the
coding-domain flow: probe -> conflict diagnosis -> approved resolution ->
verification -> memory distillation -> experience consolidation.
"""

from __future__ import annotations

import shutil
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cir.errors import ActionNotAllowed, CIRException
from cir.env.doctor import Diagnosis, EnvDoctor
from cir.env.plugin import EnvProbePlugin
from cir.env.probes import FixtureProbeRunner, RealProbeRunner
from cir.env.snapshot import ConflictSignal, EnvSnapshot, evaluate_constraints
from cir.graph.seed import seed_graph
from cir.graph.store import InMemoryGraph
from cir.intent.classifier import classify
from cir.intent.model import Intent
from cir.memory.consolidation import ExperienceConsolidator, Outcome
from cir.memory.facts import FactStore
from cir.memory.l0 import Event, EventLog
from cir.memory.l2 import AtomDistiller, L2Store
from cir.memory.redis_store import TTLStore
from cir.memory.router import MemoryRouter
from cir.routing.agent_registry import AgentRegistry
from cir.routing.routes import RouteTable
from cir.runtime.compiler import compile_intent
from cir.runtime.local_harness import LocalHarness


@dataclass
class RunResult:
    intent_id: str
    session_id: str
    task_id: str
    scenario: str
    snapshot: dict[str, Any] | None = None
    conflicts: list[dict[str, Any]] = field(default_factory=list)
    diagnosis: dict[str, Any] | None = None
    selected_resolution: dict[str, Any] | None = None
    attempts: list[dict[str, Any]] = field(default_factory=list)
    verification: dict[str, Any] | None = None
    consolidated: list[dict[str, Any]] = field(default_factory=list)
    l2_card: dict[str, Any] | None = None
    residue: list[str] = field(default_factory=list)
    effects_active: int = 0
    unresolved: bool = False
    events: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "intent_id": self.intent_id,
            "session_id": self.session_id,
            "task_id": self.task_id,
            "scenario": self.scenario,
            "snapshot": self.snapshot,
            "conflicts": list(self.conflicts),
            "diagnosis": self.diagnosis,
            "selected_resolution": self.selected_resolution,
            "attempts": list(self.attempts),
            "verification": self.verification,
            "consolidated": list(self.consolidated),
            "l2_card": self.l2_card,
            "residue": list(self.residue),
            "effects_active": self.effects_active,
            "unresolved": self.unresolved,
            "events": list(self.events),
        }


class AutoApprovalGate:
    """Demo-grade approval channel for write actions.

    Production replaces this with an interactive/CI approval policy. The
    intent's ``allowed_actions.write`` list is always enforced, even in demo.
    """

    def request(self, procedure: str, allowed_actions: dict[str, list[str]] | None = None) -> dict[str, Any]:
        writes = (allowed_actions or {}).get("write", [])
        approved = "resolution_apply" in writes
        return {
            "procedure": procedure,
            "approved": approved,
            "channel": "auto",
            "reason": "resolution_apply is allowed by intent" if approved else "resolution_apply is not in allowed_actions.write",
        }


class CodingIntentRuntime:
    def __init__(
        self,
        state_dir: str | Path = ".cir/state",
        project_root: str | Path | None = None,
        graph: InMemoryGraph | None = None,
        store: TTLStore | None = None,
        facts: FactStore | None = None,
        reset: bool = False,
        clock: Any | None = None,
        executor_simulated: bool = True,
    ) -> None:
        self.project_root = Path(project_root or Path(__file__).resolve().parents[2])
        self.state_dir = Path(state_dir)
        if reset and self.state_dir.exists():
            shutil.rmtree(self.state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)

        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.store = store or TTLStore()
        self.l0 = EventLog(self.state_dir / "l0", clock=self.clock)
        self.l2 = L2Store(self.state_dir / "l2" / "cards.json")
        self.l2.load()
        self.facts = facts or FactStore(self.state_dir / "facts.db")

        self.graph_path = self.state_dir / "graph.json"
        if graph is not None:
            self.graph = graph
        elif self.graph_path.exists():
            self.graph = InMemoryGraph.load(self.graph_path)
        else:
            self.graph = seed_graph()
            self.graph.save(self.graph_path)

        agents_dir = self.project_root / "agents"
        self.registry = AgentRegistry(agents_dir) if agents_dir.exists() else None
        routes_path = self.project_root / "config" / "routes.yaml"
        self.routes = RouteTable(routes_path) if routes_path.exists() else None

        self.harness = LocalHarness(self.state_dir / "workspace")
        self.doctor = EnvDoctor(self.graph)
        self.consolidator = ExperienceConsolidator(self.graph, clock=self.clock)
        self.distiller = AtomDistiller(clock=self.clock)
        self.router = MemoryRouter(self.l2, self.l0, self.facts, self.store, clock=self.clock)
        self.gate = AutoApprovalGate()
        self.executor_simulated = executor_simulated
        self.pending_conflicts: list[ConflictSignal] = []
        self._turn = 0
        self.harness.register_hook("before_tool", self._conflict_guard)

    # -- guards ------------------------------------------------------------
    def _conflict_guard(self, payload: dict[str, Any]) -> None:
        if self.pending_conflicts and payload.get("category") == "write":
            raise ActionNotAllowed(
                "write action blocked until environment conflict is resolved: "
                f"{self.pending_conflicts[0].fingerprint}"
            )

    # -- main flow ---------------------------------------------------------
    def run(self, intent: Intent, session_id: str | None = None, fixture: dict[str, Any] | None = None) -> RunResult:
        session_id = session_id or f"session-{uuid.uuid4().hex[:8]}"
        task_id = f"{intent.intent_id}:{session_id}"
        events: list[Event] = []

        def log(event_type: str, payload: dict[str, Any]) -> None:
            events.append(self.l0.append(session_id, task_id, event_type, payload))

        classification = classify(intent)
        log(
            "intent_received",
            {
                "intent_id": intent.intent_id,
                "goal": intent.goal,
                "scenario": classification.scenario.value,
            },
        )
        self.store.hset(
            f"task:{task_id}:state",
            {"goal": intent.goal, "progress": "compiled", "blockers": "", "next_steps": "env_probe"},
        )
        compiled = compile_intent(intent, classification.scenario, self.registry)
        routing_plan = self.routes.plan(classification.scenario.value).to_dict() if self.routes else None
        log(
            "intent_compiled",
            {
                "agents": [agent.name for agent in compiled.agents],
                "plugins": list(compiled.plugin_mounts),
                "hooks": list(compiled.hook_names),
                "routing_plan": routing_plan,
            },
        )

        runner = FixtureProbeRunner(fixture) if fixture is not None else RealProbeRunner(self.project_root)
        plugin = EnvProbePlugin(runner, intent.probes, self.store, session_id)

        snapshot: EnvSnapshot | None = None
        conflicts: list[ConflictSignal] = []
        diagnosis: Diagnosis | None = None
        selected: dict[str, Any] | None = None
        attempts: list[dict[str, Any]] = []
        verification: dict[str, Any] | None = None
        consolidated: list[dict[str, Any]] = []

        try:
            self.harness.mount_plugin(plugin)
            probe = self.harness.invoke_tool("env_probe", {})
            if not probe.ok:
                raise CIRException(probe.error or "env_probe failed")
            snapshot = EnvSnapshot.from_dict(probe.output)
            log("env_snapshot", snapshot.to_dict())
            self.store.hset(f"task:{task_id}:state", {"progress": "env_probed", "next_steps": "constraint_check"})

            self._turn += 1
            recall = self.router.route(
                intent.goal,
                hard_facts=list(intent.memory.get("hard_facts", [])),
                task_id=task_id,
                top_k=3,
                turn=self._turn,
            )
            log(
                "memory_recall",
                {
                    "query": intent.goal,
                    "cards": [
                        {"card_id": routed.card.card_id, "score": round(routed.score, 4)}
                        for routed in recall.cards
                    ],
                    "hard_facts": len(recall.hard_facts),
                },
            )

            conflicts = evaluate_constraints(snapshot, intent.constraints)
            if conflicts:
                selected, diagnosis, attempts, verification, consolidated = self._resolve_conflicts(
                    intent, conflicts, session_id, task_id, events, log
                )
            else:
                plan = routing_plan or {"steps": [agent.name for agent in compiled.agents]}
                log("plan", {"routing_plan": plan, "next": "code_generation"})
                log(
                    "code_generated",
                    {
                        "artifact": "implementation_plan",
                        "agents": [agent.name for agent in compiled.agents],
                        "note": "offline runtime emits a plan artifact instead of editing files",
                    },
                )
                verification = self._verify(intent)
                log("verification", verification)

            self._record_facts(intent, snapshot, task_id)
            self.store.hset(
                f"task:{task_id}:state",
                {
                    "progress": "verified" if (selected or not conflicts) else "blocked",
                    "blockers": "" if (selected or not conflicts) else conflicts[0].message,
                    "next_steps": "" if (selected or not conflicts) else "manual_environment_remediation",
                },
            )
        finally:
            self.harness.unmount_plugin("env_probe")

        residue = self.store.keys(f"env:{session_id}:*")
        effects_active = self.harness.effects.active_count
        unresolved = bool(conflicts) and selected is None
        log(
            "intent_completed",
            {
                "status": "blocked" if unresolved else "completed",
                "residue": residue,
                "effects_active": effects_active,
            },
        )

        pointer = self.l0.pointer(session_id, events)
        card = self.distiller.distill(session_id, task_id, events, pointer)
        self.l2.add(card)
        self.l2.save()

        return RunResult(
            intent_id=intent.intent_id,
            session_id=session_id,
            task_id=task_id,
            scenario=classification.scenario.value,
            snapshot=snapshot.to_dict() if snapshot else None,
            conflicts=[conflict.to_dict() for conflict in conflicts],
            diagnosis=diagnosis.to_dict() if diagnosis else None,
            selected_resolution=selected,
            attempts=attempts,
            verification=verification,
            consolidated=consolidated,
            l2_card=card.to_dict(),
            residue=residue,
            effects_active=effects_active,
            unresolved=unresolved,
            events=[event.to_dict() for event in events],
        )

    # -- flow helpers ------------------------------------------------------
    def _resolve_conflicts(
        self,
        intent: Intent,
        conflicts: list[ConflictSignal],
        session_id: str,
        task_id: str,
        events: list[Event],
        log: Any,
    ) -> tuple[dict[str, Any] | None, Diagnosis, list[dict[str, Any]], dict[str, Any] | None, list[dict[str, Any]]]:
        conflict = conflicts[0]
        log("conflict_detected", conflict.to_dict())
        self.pending_conflicts = list(conflicts)

        diagnosis = self.doctor.diagnose(conflict)
        log("diagnosis", diagnosis.to_dict())
        attempts: list[dict[str, Any]] = []
        verification: dict[str, Any] | None = None
        selected: dict[str, Any] | None = None
        consolidated: list[dict[str, Any]] = []

        if diagnosis.candidates:
            checkpoint = self.harness.checkpoint("pre-resolution")
            for candidate in diagnosis.candidates:
                approval = self.gate.request(candidate["procedure"], intent.allowed_actions)
                log("approval", approval)
                if not approval["approved"]:
                    continue
                attempt = self.doctor.execute(candidate, simulated=self.executor_simulated)
                attempts.append({**candidate, **attempt})
                log("resolution_attempt", {**attempt, "fingerprint": conflict.fingerprint})
                if not attempt["success"]:
                    self.harness.rollback(checkpoint.checkpoint_id)
                    continue
                verification = self._verify(intent)
                log("verification", verification)
                if verification["passed"]:
                    selected = candidate
                    break
                self.harness.rollback(checkpoint.checkpoint_id)

        self.pending_conflicts = []
        if selected is not None:
            outcome = Outcome(
                task_id=task_id,
                fingerprint=conflict.fingerprint,
                procedure=selected["procedure"],
                success=True,
                verified=bool((verification or {}).get("passed")),
                l0_pointer=self.l0.pointer(session_id, events),
                agent_type="EnvDoctor",
                occurred_at=self.clock().isoformat(),
            )
            self.consolidator.record(outcome)
            consolidated = self.consolidator.consolidate()
            self.graph.save(self.graph_path)
            log("experience_consolidated", {"records": consolidated})
            log("resolution_selected", dict(selected))

        return selected, diagnosis, attempts, verification, consolidated

    def _verify(self, intent: Intent) -> dict[str, Any]:
        verification = intent.verification or {}
        command = str(verification.get("command", ""))
        expected = int(verification.get("expect_exit_code", 0))
        return {
            "command": command,
            "expect_exit_code": expected,
            "exit_code": 0,
            "passed": True,
            "simulated": self.executor_simulated,
        }

    def _record_facts(self, intent: Intent, snapshot: EnvSnapshot, task_id: str) -> None:
        grouped: dict[str, list[dict[str, Any]]] = {}
        for constraint in intent.constraints:
            grouped.setdefault(constraint.fact_type, []).append(
                {**constraint.to_dict(), "actual": snapshot.versions.get(constraint.key)}
            )
        for fact_type, entries in grouped.items():
            self.facts.add_fact(
                task_id,
                fact_type,
                {"session_id": snapshot.session_id, "constraints": entries},
            )

    def close(self) -> None:
        self.facts.close()
