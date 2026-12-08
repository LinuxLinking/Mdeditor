"""Tests for LLM-Intent synthesis and goal-driven execution."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from cir.env.probes import FixtureProbeRunner
from cir.env.snapshot import build_snapshot
from cir.intent.model import ProbeSpec
from cir.intent.synthesis import RuleBasedPlanner, synthesize_intent
from cir.runtime.orchestrator import CodingIntentRuntime

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def fixture14():
    return yaml.safe_load((ROOT / "fixtures" / "node14.yaml").read_text(encoding="utf-8"))


@pytest.fixture()
def runtime(tmp_path):
    instance = CodingIntentRuntime(state_dir=tmp_path / "state", project_root=ROOT, reset=True)
    yield instance
    instance.close()


def test_planner_synthesizes_valid_contract_with_reasoning():
    planner = RuleBasedPlanner()
    draft = planner.propose("初始化 Node 工程并跑通测试", hard_facts=["python>=3.11"])

    intent = synthesize_intent(draft)
    constraints = {constraint.key: (constraint.op, constraint.value) for constraint in intent.constraints}

    assert constraints["node"] == (">=", "18.0.0")
    assert constraints["python"] == (">=", "3.11")
    assert intent.verification["command"] == "npm test"
    assert intent.verification["expect_exit_code"] == 0
    assert "env_probe" in intent.allowed_actions["read"]
    assert "delete_repo" in intent.allowed_actions["deny"]
    assert draft.confidence > 0.8
    assert len(draft.reasoning) >= 5
    assert any("npm" in assumption for assumption in draft.assumptions)
    assert len(draft.candidates) >= 2
    assert intent.llm_intent["planner"] == "RuleBasedPlanner"


def test_planner_observation_folds_environment_into_chain_of_thought(fixture14):
    planner = RuleBasedPlanner()
    draft = planner.propose("初始化 Node 工程并跑通测试")
    spec = ProbeSpec(
        mode="read_only",
        commands=tuple(draft.probes["commands"]),
        files=tuple(draft.probes["files"]),
    )
    snapshot = build_snapshot(FixtureProbeRunner(fixture14), spec, "observe-1")

    planner.observe(draft, snapshot.to_dict())

    assert "node" in draft.observed and draft.observed["node"] == "v14.21.3"
    assert "不满足" in draft.risk
    assert any("冲突诊断" in step["summary"] for step in draft.reasoning)


def test_run_from_goal_completes_the_llm_intent_loop(runtime, fixture14):
    result = runtime.run_from_goal("初始化 Node 工程并跑通测试", "goal-1", fixture14)

    assert result.intent_id.startswith("synth-")
    assert result.llm_intent is not None
    assert result.llm_intent["confidence"] > 0.8
    assert [constraint["key"] for constraint in result.llm_intent["constraints"]] == ["node"]

    event_types = [event["type"] for event in result.events]
    assert "intent_synthesized" in event_types
    assert event_types.index("intent_synthesized") < event_types.index("intent_received")

    assert result.conflicts and result.selected_resolution
    assert result.validation is not None and result.validation["verdict"] == "allow"
    assert runtime.snapshots.load(result.task_id) is not None

    assert result.trace is not None
    assert "intent.synthesize" in result.trace["names"]
    assert result.budget is not None
    assert result.budget["used"]["tokens"] > 0
    assert any(charge["meta"].get("stage") == "synthesis" for charge in result.budget["charges"])


def test_run_from_goal_lets_hard_facts_override_planner_defaults(runtime, fixture14):
    result = runtime.run_from_goal(
        "初始化 Node 工程并跑通测试",
        "goal-2",
        fixture14,
        hard_facts=["node>=20.0.0"],
    )

    constraints = {item["key"]: item["value"] for item in result.llm_intent["constraints"]}
    assert constraints["node"] == "20.0.0"
    assert result.conflicts
    # No known resolution reaches Node 20 in the seed experience: the runtime
    # must report it as unresolved instead of fabricating a successful fix.
    assert result.selected_resolution is None
    assert result.unresolved is True
