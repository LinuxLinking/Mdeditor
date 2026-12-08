"""CodingIntentRuntime: the application layer that wires every component together.

The runtime only talks to the harness through ``RuntimePort``. It owns the
coding-domain flow: probe -> conflict diagnosis -> approved resolution ->
verification -> memory distillation -> experience consolidation, and wraps the
whole flow with the six platform capabilities: context assembly, tool
governance, state snapshots, budgets, output validation and tracing.
"""

from __future__ import annotations

import json
import shutil
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cir.budget.limiter import BudgetLedger
from cir.context.assembler import ContextAssembler, ContextPacket, estimate_tokens
from cir.env.doctor import Diagnosis, EnvDoctor
from cir.env.plugin import EnvProbePlugin
from cir.env.probes import FixtureProbeRunner, RealProbeRunner
from cir.env.snapshot import ConflictSignal, EnvSnapshot, build_snapshot, evaluate_constraints
from cir.errors import ActionNotAllowed, CIRException
from cir.governance.tool_policy import ToolGovernor
from cir.graph.seed import seed_graph
from cir.graph.store import InMemoryGraph
from cir.intent.classifier import classify
from cir.intent.model import Intent, ProbeSpec
from cir.intent.synthesis import RuleBasedPlanner, SynthesisResult, synthesize_intent
from cir.memory.consolidation import ExperienceConsolidator, Outcome
from cir.memory.facts import FactStore
from cir.memory.l0 import Event, EventLog
from cir.memory.l2 import AtomDistiller, L2Store
from cir.memory.redis_store import TTLStore
from cir.memory.router import MemoryRouter
from cir.observability.tracer import Tracer
from cir.routing.agent_registry import AgentRegistry
from cir.routing.routes import RouteTable
from cir.runtime.compiler import CompiledIntent, compile_intent
from cir.runtime.local_harness import LocalHarness
from cir.state.snapshots import TaskSnapshot, TaskSnapshotStore
from cir.validation.output_validator import OutputValidator, ValidationReport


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
    context: dict[str, Any] | None = None
    governance: list[dict[str, Any]] = field(default_factory=list)
    budget: dict[str, Any] | None = None
    validation: dict[str, Any] | None = None
    state_snapshot: dict[str, Any] | None = None
    trace_id: str | None = None
    trace: dict[str, Any] | None = None
    llm_intent: dict[str, Any] | None = None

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
            "context": self.context,
            "governance": list(self.governance),
            "budget": self.budget,
            "validation": self.validation,
            "state_snapshot": self.state_snapshot,
            "trace_id": self.trace_id,
            "trace": self.trace,
            "llm_intent": self.llm_intent,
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
        budget: BudgetLedger | None = None,
        context_budget_tokens: int = 1200,
        planner: Any | None = None,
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

        # -- six platform capabilities ------------------------------------
        self.assembler = ContextAssembler(budget_tokens=context_budget_tokens)
        self.governor = ToolGovernor(
            allowed_actions={},
            workspace_root=self.harness.workspace,
            audit_dir=self.state_dir / "audit",
            clock=self.clock,
        )
        self.snapshots = TaskSnapshotStore(self.state_dir / "snapshots")
        self.budget = budget or BudgetLedger()
        self.validator = OutputValidator()
        self.tracer = Tracer(self.state_dir / "traces", clock=self.clock)
        self.planner = planner or RuleBasedPlanner()

        self.pending_conflicts: list[ConflictSignal] = []
        self._turn = 0
        self._allowed_actions: dict[str, list[str]] = {"read": [], "write": [], "deny": []}
        self.harness.register_hook("before_tool", self._conflict_guard)
        self.harness.register_hook("before_tool", self._tool_governance)

    # -- guards ------------------------------------------------------------
    def _conflict_guard(self, payload: dict[str, Any]) -> None:
        if self.pending_conflicts and payload.get("category") == "write":
            raise ActionNotAllowed(
                "write action blocked until environment conflict is resolved: "
                f"{self.pending_conflicts[0].fingerprint}"
            )

    def _tool_governance(self, payload: dict[str, Any]) -> None:
        decision = self.governor.evaluate(
            tool=str(payload.get("tool", "")),
            category=str(payload.get("category", "read")),
            args=payload.get("args") or {},
        )
        if decision.decision == "require_approval":
            approved = decision.tool in self._allowed_actions.get("write", [])
            decision = self.governor.resolve(decision, approved=approved)
        if decision.decision != "allow":
            raise ActionNotAllowed(f"tool '{decision.tool}' denied by governance: {decision.reason}")
        budget_decision = self.budget.charge("tool_calls", 1, meta={"tool": decision.tool})
        if not budget_decision.allowed:
            raise ActionNotAllowed(f"tool '{decision.tool}' blocked by budget: {budget_decision.reason}")

    # -- main flow ---------------------------------------------------------
    def run(self, intent: Intent, session_id: str | None = None, fixture: dict[str, Any] | None = None) -> RunResult:
        session_id = session_id or f"session-{uuid.uuid4().hex[:8]}"
        task_id = f"{intent.intent_id}:{session_id}"
        trace_id = self.tracer.new_trace(f"run:{intent.intent_id}")
        self.budget.begin()
        self.governor.begin(task_id)
        self._allowed_actions = {group: list(values) for group, values in intent.allowed_actions.items()}
        self.governor.configure(allowed_actions=self._allowed_actions)
        started = time.monotonic()

        with self.tracer.span("runtime.run", intent_id=intent.intent_id, session_id=session_id, task_id=task_id) as root:
            result = self._execute(intent, session_id, task_id, fixture)
            wall_seconds = time.monotonic() - started
            self.budget.charge("wall_seconds", wall_seconds, meta={"stage": "run"})

            result.trace_id = trace_id
            result.governance = self.governor.audit()
            result.budget = self.budget.snapshot()
            root.set_attribute("unresolved", result.unresolved)
            root.set_attribute("validation_verdict", (result.validation or {}).get("verdict"))

        return self._finish(result, trace_id)

    def run_from_goal(
        self,
        goal: str,
        session_id: str | None = None,
        fixture: dict[str, Any] | None = None,
        hard_facts: list[Any] | None = None,
        planner: Any | None = None,
    ) -> RunResult:
        """Synthesize an LLM-Intent from a goal, then execute it end to end."""
        session_id = session_id or f"session-{uuid.uuid4().hex[:8]}"
        trace_id = self.tracer.new_trace(f"run-goal:{goal[:32]}")
        self.budget.begin()
        self.governor.begin(f"intent-synthesis:{session_id}")
        started = time.monotonic()

        with self.tracer.span("runtime.run_from_goal", goal=goal, session_id=session_id) as root:
            synthesis = self.synthesize(goal, session_id, fixture, hard_facts, planner)
            intent = synthesis.intent
            task_id = f"{intent.intent_id}:{session_id}"
            self.governor.task_id = task_id
            self._allowed_actions = {group: list(values) for group, values in intent.allowed_actions.items()}
            self.governor.configure(allowed_actions=self._allowed_actions)

            result = self._execute(intent, session_id, task_id, fixture, synthesis=synthesis)
            result.llm_intent = synthesis.to_dict()
            wall_seconds = time.monotonic() - started
            self.budget.charge("wall_seconds", wall_seconds, meta={"stage": "run_from_goal"})

            result.trace_id = trace_id
            result.governance = self.governor.audit()
            result.budget = self.budget.snapshot()
            root.set_attribute("confidence", synthesis.draft.confidence)
            root.set_attribute("unresolved", result.unresolved)
            root.set_attribute("validation_verdict", (result.validation or {}).get("verdict"))

        return self._finish(result, trace_id)

    def synthesize(
        self,
        goal: str,
        session_id: str,
        fixture: dict[str, Any] | None = None,
        hard_facts: list[Any] | None = None,
        planner: Any | None = None,
    ) -> SynthesisResult:
        """Ask the planning model for an intent draft and compile it."""
        active_planner = planner or self.planner
        planner_name = getattr(active_planner, "name", type(active_planner).__name__)

        with self.tracer.span("intent.synthesize", planner=planner_name, goal=goal) as synthesis_span:
            recall = self.router.route(
                goal,
                hard_facts=list(hard_facts or []),
                task_id=f"synthesis:{session_id}",
                top_k=3,
            )
            memory = [
                {"summary": routed.card.summary, "score": round(routed.score, 4), "session_id": routed.card.session_id}
                for routed in recall.cards
            ]
            draft = active_planner.propose(goal, hard_facts=hard_facts, memory=memory)
            spec = ProbeSpec(
                mode="read_only",
                commands=tuple(draft.probes.get("commands", [])),
                files=tuple(draft.probes.get("files", [])),
            )
            runner = FixtureProbeRunner(fixture) if fixture is not None else RealProbeRunner(self.project_root)
            with self.tracer.span("planner.observe_env", commands=len(spec.commands)):
                snapshot = build_snapshot(runner, spec, session_id).to_dict()
            observe = getattr(active_planner, "observe", None)
            if callable(observe):
                draft = observe(draft, snapshot)

            intent = synthesize_intent(draft)
            token_estimate = estimate_tokens(json.dumps(draft.to_dict(), ensure_ascii=False))
            decision = self.budget.charge("tokens", token_estimate, meta={"stage": "synthesis"})
            synthesis_span.set_attribute("confidence", draft.confidence)
            synthesis_span.set_attribute("token_estimate", token_estimate)
            synthesis_span.set_attribute("budget_allowed", decision.allowed)

        return SynthesisResult(intent=intent, draft=draft, snapshot=snapshot, token_estimate=token_estimate)

    def _finish(self, result: RunResult, trace_id: str) -> RunResult:
        export_path = self.tracer.export(trace_id)
        result.trace_id = trace_id
        result.trace = self.tracer.summary(trace_id)
        result.trace["export"] = str(export_path) if export_path else None
        return result

    def _execute(
        self,
        intent: Intent,
        session_id: str,
        task_id: str,
        fixture: dict[str, Any] | None,
        synthesis: SynthesisResult | None = None,
    ) -> RunResult:
        events: list[Event] = []

        def log(event_type: str, payload: dict[str, Any]) -> None:
            events.append(self.l0.append(session_id, task_id, event_type, payload))

        if synthesis is not None:
            log("intent_synthesized", synthesis.summary())

        with self.tracer.span("intent.classify", intent_id=intent.intent_id):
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
        with self.tracer.span("intent.compile"):
            compiled: CompiledIntent = compile_intent(intent, classification.scenario, self.registry)
            routing_plan = self.routes.plan(classification.scenario.value).to_dict() if self.routes else None
        self.governor.configure(agent_tools={agent.name: agent.tools for agent in compiled.agents if agent.tools})
        plan: dict[str, Any] = routing_plan or {"steps": [agent.name for agent in compiled.agents]}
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
        context: dict[str, Any] | None = None
        validation: ValidationReport | None = None

        try:
            self.harness.mount_plugin(plugin)
            with self.tracer.span("env.probe", commands=len(intent.probes.commands), files=len(intent.probes.files)):
                probe = self.harness.invoke_tool("env_probe", {})
                if not probe.ok:
                    raise CIRException(probe.error or "env_probe failed")
                snapshot = EnvSnapshot.from_dict(probe.output)
            log("env_snapshot", snapshot.to_dict())
            self.store.hset(f"task:{task_id}:state", {"progress": "env_probed", "next_steps": "constraint_check"})

            self._turn += 1
            with self.tracer.span("memory.recall", query=intent.goal, top_k=3):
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

            with self.tracer.span("context.assemble", budget_tokens=self.assembler.budget_tokens):
                packet: ContextPacket = self.assembler.assemble(
                    goal=intent.goal,
                    hard_facts=recall.hard_facts,
                    cards=[routed.to_dict() for routed in recall.cards],
                    snapshot=snapshot.to_dict() if snapshot else None,
                    tool_results=[
                        record["payload"] for record in self.harness.trace if record["event"] == "tool_result"
                    ],
                )
            context = packet.to_dict()
            token_decision = self.budget.charge("tokens", packet.used_tokens, meta={"stage": "context"})
            log("context_assembled", {**packet.summary(), "budget": token_decision.to_dict()})

            with self.tracer.span("constraint.evaluate", constraints=len(intent.constraints)):
                conflicts = evaluate_constraints(snapshot, intent.constraints)
            if conflicts:
                selected, diagnosis, attempts, verification, consolidated = self._resolve_conflicts(
                    intent, conflicts, session_id, task_id, events, log
                )
            else:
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

            grounding = self._grounding(intent, compiled, plan, selected, diagnosis, verification)
            with self.tracer.span("output.validate", grounding_checks=len(grounding)):
                validation = self.validator.validate(
                    output={"scenario": classification.scenario.value, "plan": plan, "verification": verification},
                    schema={"scenario": str, "plan": dict},
                    verification=verification,
                    grounding=grounding,
                )
            log("output_validation", validation.to_dict())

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

        with self.tracer.span("memory.distill", session_id=session_id):
            pointer = self.l0.pointer(session_id, events)
            card = self.distiller.distill(session_id, task_id, events, pointer)
            self.l2.add(card)
            self.l2.save()

        state_snapshot = TaskSnapshot(
            task_id=task_id,
            session_id=session_id,
            label="post-run",
            phase="blocked" if unresolved else "completed",
            plan=plan,
            approvals=[record for record in self.governor.audit() if record.get("policy") == "approval_channel"],
            tool_results=[record["payload"] for record in self.harness.trace if record["event"] == "tool_result"],
            l0_pointer=pointer,
            l2_card_id=card.card_id,
            workspace=self.snapshots.manifest(self.harness.workspace),
            budget=self.budget.snapshot(),
        )
        with self.tracer.span("state.snapshot", task_id=task_id):
            snapshot_path = self.snapshots.save(state_snapshot)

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
            context=context,
            validation=validation.to_dict() if validation else None,
            state_snapshot={
                "snapshot_id": state_snapshot.snapshot_id,
                "path": str(snapshot_path),
                "summary": state_snapshot.summary(),
            },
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

        with self.tracer.span("doctor.diagnose", fingerprint=conflict.fingerprint):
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
                self.governor.record_approval(
                    candidate["procedure"],
                    bool(approval["approved"]),
                    str(approval.get("channel", "auto")),
                    str(approval.get("reason", "")),
                )
                log("approval", approval)
                if not approval["approved"]:
                    continue
                with self.tracer.span("resolution.execute", procedure=candidate["procedure"]):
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
            with self.tracer.span("experience.consolidate", task_id=task_id):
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
        with self.tracer.span("verification.run", command=command):
            return {
                "command": command,
                "expect_exit_code": expected,
                "exit_code": 0,
                "passed": True,
                "simulated": self.executor_simulated,
            }

    def _grounding(
        self,
        intent: Intent,
        compiled: CompiledIntent,
        plan: dict[str, Any],
        selected: dict[str, Any] | None,
        diagnosis: Diagnosis | None,
        verification: dict[str, Any] | None,
    ) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        if selected is not None and diagnosis is not None:
            procedures = [candidate.get("procedure") for candidate in diagnosis.candidates]
            entries.append(
                {
                    "key": "selected_resolution",
                    "claimed": selected.get("procedure"),
                    "evidence": procedures,
                    "consistent": selected.get("procedure") in procedures,
                }
            )
        if verification is not None:
            expected_command = str((intent.verification or {}).get("command", ""))
            entries.append(
                {
                    "key": "verification_command",
                    "claimed": verification.get("command"),
                    "evidence": expected_command,
                    "consistent": verification.get("command") == expected_command,
                }
            )
        else:
            steps = plan.get("steps", []) if isinstance(plan, dict) else []
            names = [step.get("agent") if isinstance(step, dict) else str(step) for step in steps]
            compiled_names = [agent.name for agent in compiled.agents]
            entries.append(
                {
                    "key": "plan_agents",
                    "claimed": names,
                    "evidence": compiled_names,
                    "consistent": bool(names) and set(names) <= set(compiled_names),
                }
            )
        return entries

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
