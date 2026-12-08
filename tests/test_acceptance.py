"""Acceptance tests mapped to the PRD acceptance criteria."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
import yaml

from cir.errors import ActionNotAllowed, IntentValidationError, ProbeNotAllowed
from cir.env.plugin import EnvProbePlugin
from cir.env.probes import FixtureProbeRunner, RealProbeRunner
from cir.graph.seed import seed_graph
from cir.intent.classifier import Scenario, classify
from cir.intent.loader import load_intent, validate_document
from cir.memory.facts import FactStore
from cir.memory.redis_store import TTLStore
from cir.routing.a2a import A2ARouter, TaskState
from cir.routing.routes import RouteTable
from cir.runtime.local_harness import LocalHarness
from cir.runtime.orchestrator import CodingIntentRuntime

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def intent():
    return load_intent(ROOT / "intents" / "example_coding_intent.yaml")


@pytest.fixture()
def fixture14():
    return yaml.safe_load((ROOT / "fixtures" / "node14.yaml").read_text(encoding="utf-8"))


@pytest.fixture()
def runtime(tmp_path):
    instance = CodingIntentRuntime(state_dir=tmp_path / "state", project_root=ROOT, reset=True)
    yield instance
    instance.close()


def _event_types(result) -> list[str]:
    return [event["type"] for event in result.events]


def test_environment_conflict_is_detected_before_code_generation(runtime, intent, fixture14):
    result = runtime.run(intent, "s1", fixture14)
    event_types = _event_types(result)

    assert result.conflicts
    assert result.conflicts[0]["kind"] == "VERSION_CONFLICT"
    assert result.conflicts[0]["fingerprint"] == "node>=18"
    assert result.snapshot["versions"]["node"] == "v14.21.3"
    assert "conflict_detected" in event_types
    assert "code_generated" not in event_types
    assert event_types.index("conflict_detected") < event_types.index("intent_completed")


def test_doctor_returns_at_least_two_graph_candidates(runtime, intent, fixture14):
    result = runtime.run(intent, "s1", fixture14)
    candidates = result.diagnosis["candidates"]

    assert len(candidates) >= 2
    assert all(candidate["procedure"] for candidate in candidates)
    assert any(candidate["negative"] for candidate in candidates)
    assert result.selected_resolution["procedure"] == "nvm install 18 && nvm use 18"
    assert result.verification["passed"] is True


def test_memory_layering_and_l0_precedence(runtime, intent, fixture14):
    for index in range(3):
        runtime.run(intent, f"session-{index}", fixture14)

    routing = runtime.router.route("node 版本冲突 如何解决", top_k=3)
    assert routing.cards
    assert any("node" in routed.card.summary.lower() for routed in routing.cards)

    card = next(routed.card for routed in routing.cards if "node" in routed.card.summary.lower())
    detail = runtime.router.open_detail(card)
    assert any(event.type == "env_snapshot" for event in detail)

    grounded = runtime.router.ground_claim(card, "node", "18.0.0")
    assert grounded.source == "L0"
    assert grounded.l0_value.startswith("v14")
    assert grounded.consistent is False


def test_experience_consolidation_after_two_tasks(runtime, intent, fixture14):
    first = runtime.run(intent, "s1", fixture14)
    assert first.consolidated == []
    assert not [edge for edge in runtime.graph.edges if edge.props.get("source") == "consolidated" and edge.type == "RESOLVED_BY"]

    second = runtime.run(intent, "s2", fixture14)
    assert second.consolidated
    consolidated = [
        edge
        for edge in runtime.graph.edges
        if edge.type == "RESOLVED_BY" and edge.props.get("source") == "consolidated"
    ]
    assert consolidated
    assert consolidated[0].props["observed"] >= 2
    assert consolidated[0].props["success_rate"] >= 0.8
    episodes = [node for node in runtime.graph.nodes.values() if node.type == "Episode"]
    assert len(episodes) >= 2
    assert all(node.props.get("l0_pointer") for node in episodes)

    third = runtime.run(intent, "s3", fixture14)
    assert any(candidate["source"] == "consolidated" for candidate in third.diagnosis["candidates"])


def test_plugin_unmount_leaves_no_residue(runtime, intent, fixture14):
    result = runtime.run(intent, "s1", fixture14)

    assert result.residue == []
    assert result.effects_active == 0
    assert runtime.harness.effects.active_count == 0
    assert runtime.store.keys("env:*") == []
    assert "env_probe" not in runtime.harness.tools.names()


def test_plugin_mount_creates_and_removes_all_side_effects(tmp_path, intent, fixture14):
    harness = LocalHarness(tmp_path / "workspace")
    store = TTLStore()
    plugin = EnvProbePlugin(FixtureProbeRunner(fixture14), intent.probes, store, "plug-session")

    harness.mount_plugin(plugin)
    probe = harness.invoke_tool("env_probe", {})
    assert probe.ok
    assert store.exists("env:plug-session:snapshot")
    assert "env_probe" in harness.tools.names()
    assert harness.effects.active_count == 3

    harness.unmount_plugin("env_probe")
    assert not store.exists("env:plug-session:snapshot")
    assert "env_probe" not in harness.tools.names()
    assert plugin.connection is not None and plugin.connection.closed
    assert harness.effects.active_count == 0


def test_facts_version_chain_is_append_only(tmp_path):
    store = FactStore(tmp_path / "facts.db")
    try:
        first = store.add_fact("task-1", "env_baseline", {"node": ">=18"})
        second = store.add_fact("task-1", "env_baseline", {"node": ">=20"})

        assert first["version"] == 1
        assert second["version"] == 2
        assert second["parent_version_id"] == first["fact_id"]
        assert store.get_fact(first["fact_id"])["status"] == "superseded"
        assert store.get_fact(second["fact_id"])["status"] == "active"

        active = store.active_facts("task-1")
        assert len(active) == 1
        assert active[0]["content"]["node"] == ">=20"

        history = store.history("task-1")
        assert [row["version"] for row in history] == [1, 2]
        assert history[0]["status"] == "superseded"
    finally:
        store.close()


def test_intent_validation_rejects_invalid_documents(intent):
    with pytest.raises(IntentValidationError):
        validate_document({"api_version": "cir/v1"})

    mutated = copy.deepcopy(intent.raw)
    mutated["env_probes"]["mode"] = "write"
    with pytest.raises(IntentValidationError):
        validate_document(mutated)

    mutated = copy.deepcopy(intent.raw)
    mutated["constraints"][0]["op"] = "~="
    with pytest.raises(IntentValidationError):
        validate_document(mutated)


def test_scenario_classifier(intent):
    classification = classify(intent)
    assert classification.scenario is Scenario.ENV_OP
    assert classification.reasons


def test_routing_table_and_a2a_envelope():
    table = RouteTable(ROOT / "config" / "routes.yaml")
    plan = table.plan("env_op")
    assert [step.agent for step in plan.steps] == ["EnvDoctor", "CodeWriter", "TestRunner"]
    assert table.handoff("TestRunner", "verification_failed").target == "EnvDoctor"

    router = A2ARouter(table)
    task = router.create_task("init-node-project")
    assert task.state is TaskState.SUBMITTED
    router.delegate(task, "EnvDoctor", {"snapshot": {}})
    assert task.state is TaskState.WORKING
    router.complete(task, {"candidates": []})
    assert task.state is TaskState.COMPLETED
    assert len(task.artifacts) == 2


def test_write_actions_are_blocked_by_hook(tmp_path):
    harness = LocalHarness(tmp_path / "workspace")
    harness.register_tool("edit_file", lambda args: "written", category="write")

    def guard(payload):
        if payload["category"] == "write":
            raise ActionNotAllowed("write blocked by conflict guard")

    harness.register_hook("before_tool", guard)
    result = harness.invoke_tool("edit_file", {"path": "a.py"})
    assert result.ok is False
    assert "write blocked" in result.error


def test_real_probe_enforces_read_only_allowlist():
    runner = RealProbeRunner(ROOT)
    assert runner.run("node --version")
    with pytest.raises(ProbeNotAllowed):
        runner.run("rm -rf /")
    with pytest.raises(ProbeNotAllowed):
        runner.read_file("/etc/passwd")


def test_seed_graph_has_candidates_and_negative_experience():
    graph = seed_graph()
    candidates = graph.find_resolutions("node", "14", "node>=18")
    assert len(candidates) >= 2
    assert any(candidate["success_rate"] >= 0.8 for candidate in candidates)
    assert any(candidate["negative"] for candidate in candidates)


def test_harness_kernel_stays_domain_free():
    source = (ROOT / "cir" / "runtime" / "local_harness.py").read_text(encoding="utf-8").lower()
    for token in ("nvm", "neo4j", "redis", "env_snapshot", "node --version"):
        assert token not in source
