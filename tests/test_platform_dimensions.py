"""Tests for the six platform dimensions."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from cir.budget.limiter import Budget, BudgetLedger, TokenBucket
from cir.context.assembler import ContextAssembler
from cir.governance.tool_policy import ToolGovernor
from cir.intent.loader import load_intent
from cir.observability.tracer import Tracer
from cir.runtime.orchestrator import CodingIntentRuntime
from cir.state.snapshots import TaskSnapshot, TaskSnapshotStore
from cir.validation.output_validator import OutputValidator

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def intent():
    return load_intent(ROOT / "intents" / "example_coding_intent.yaml")


@pytest.fixture()
def fixture14():
    return yaml.safe_load((ROOT / "fixtures" / "node14.yaml").read_text(encoding="utf-8"))


def test_context_assembler_pins_facts_and_respects_budget():
    assembler = ContextAssembler(budget_tokens=30)
    packet = assembler.assemble(
        goal="修复 node 版本冲突",
        hard_facts=[{"content": "node>=18 必须满足，这是硬约束 " + "x" * 80}],
        snapshot={"os": "linux", "versions": {"node": "v14.21.3"}},
        cards=[{"card": {"card_id": "c1", "summary": "历史 episode " + "y" * 60, "l0_pointer": {"file": "l0.jsonl"}}, "score": 0.9}],
        tool_results=[{"tool": "env_probe", "ok": True, "output": "z" * 60}],
        budget_tokens=30,
    )

    assert packet.sections[0].name == "pinned"
    assert packet.sections[0].pinned
    assert packet.used_tokens <= packet.budget_tokens
    assert packet.messages[0]["role"] == "system"
    assert any(section.truncated for section in packet.sections) or packet.dropped


def test_tool_governor_denies_and_requires_approval(tmp_path):
    governor = ToolGovernor(
        allowed_actions={
            "read": ["env_probe", "file_read"],
            "write": ["run_command", "edit_file"],
            "deny": ["delete_repo"],
        },
        agent_tools={"EnvDoctor": ["env_probe"], "CodeWriter": ["file_read", "edit_file"]},
        workspace_root=tmp_path,
    )

    assert governor.evaluate("env_probe", "read", {}).allowed
    assert governor.evaluate("delete_repo", "write", {}).decision == "deny"
    assert governor.evaluate("env_probe", "read", {}, agent="CodeWriter").policy == "agent_tool_whitelist"
    assert governor.evaluate("env_probe", "read", {}, agent="CodeWriter").decision == "deny"

    dangerous = governor.evaluate("run_command", "write", {"command": "rm -rf /"})
    assert dangerous.decision == "deny" and dangerous.policy == "dangerous_command"

    escape = governor.evaluate("edit_file", "write", {"path": "/etc/passwd"})
    assert escape.decision == "deny" and escape.policy == "path_escape"

    pending = governor.evaluate("run_command", "write", {"command": "npm install"})
    assert pending.decision == "require_approval"
    assert governor.resolve(pending, approved=True).decision == "allow"
    assert governor.resolve(governor.evaluate("run_command", "write", {}), approved=False).decision == "deny"
    assert len(governor.audit()) >= 8


def test_task_snapshot_roundtrip_and_workspace_drift(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    target = workspace / "app.py"
    target.write_text("print('v1')\n", encoding="utf-8")

    store = TaskSnapshotStore(tmp_path / "snapshots")
    snapshot = TaskSnapshot(task_id="task:1", session_id="s1", workspace=store.manifest(workspace))
    path = store.save(snapshot)

    assert path.exists()
    loaded = store.load("task:1")
    assert loaded is not None and loaded.snapshot_id == snapshot.snapshot_id

    clean = store.resume("task:1", workspace)
    assert clean is not None and clean["can_resume"]

    target.write_text("print('v2')\n", encoding="utf-8")
    drifted = store.resume("task:1", workspace)
    assert drifted is not None and not drifted["can_resume"]
    assert drifted["workspace_drift"]["modified"] == ["app.py"]


def test_budget_ledger_and_token_bucket_degrade():
    ledger = BudgetLedger(Budget(max_tokens=100, max_tool_calls=2))
    ledger.begin()
    tokens = ledger.charge("tokens", 150)
    assert not tokens.allowed and tokens.degraded
    assert ledger.used["cost"] > 0

    calls = [ledger.charge("tool_calls", 1) for _ in range(3)]
    assert [call.allowed for call in calls] == [True, True, False]
    assert calls[-1].degraded

    bucket = TokenBucket(capacity=2, refill_per_second=0.0)
    assert bucket.try_acquire()
    assert bucket.try_acquire()
    assert not bucket.try_acquire()


def test_output_validator_blocks_policy_secret_and_grounding():
    report = OutputValidator().validate(
        output={"plan": {"command": "rm -rf /"}, "token": "AKIA" + "A" * 16},
        schema={"plan": dict},
        verification={"command": "npm test", "expect_exit_code": 0, "exit_code": 1},
        grounding=[{"key": "node", "claimed": "18", "evidence": "v14.21.3", "consistent": False}],
    )
    codes = {issue.code for issue in report.issues}

    assert report.verdict == "block"
    assert not report.passed
    assert {"dangerous_command", "secret_leak", "grounding_mismatch", "verification_exit_mismatch"} <= codes
    assert not report.retryable

    good = OutputValidator().validate(
        output={"plan": {"steps": ["EnvDoctor"]}},
        schema={"plan": dict},
        verification={"command": "npm test", "expect_exit_code": 0, "exit_code": 0},
        grounding=[{"key": "plan", "claimed": ["EnvDoctor"], "evidence": ["EnvDoctor"], "consistent": True}],
    )
    assert good.verdict == "allow" and good.passed

    retryable = OutputValidator().validate(output={}, schema={"plan": dict})
    assert retryable.verdict == "retry" and retryable.retryable


def test_tracer_builds_parent_child_tree_and_exports_jsonl(tmp_path):
    tracer = Tracer(tmp_path / "traces")
    trace_id = tracer.new_trace("test")

    with tracer.span("root"):
        with tracer.span("child", key="value"):
            pass

    spans = {span.name: span for span in tracer.spans(trace_id)}
    assert spans["child"].parent_id == spans["root"].span_id
    assert spans["child"].attributes["key"] == "value"

    path = tracer.export(trace_id)
    assert path is not None and path.exists()
    assert len(path.read_text(encoding="utf-8").splitlines()) == 2

    with pytest.raises(RuntimeError):
        with tracer.span("failure"):
            raise RuntimeError("boom")
    assert next(span for span in tracer.spans(trace_id) if span.name == "failure").status == "error"


def test_runtime_emits_evidence_for_all_six_dimensions(tmp_path, intent, fixture14):
    runtime = CodingIntentRuntime(state_dir=tmp_path / "state", project_root=ROOT, reset=True)
    try:
        result = runtime.run(intent, "s1", fixture14)
    finally:
        runtime.close()

    event_types = [event["type"] for event in result.events]
    assert "context_assembled" in event_types
    assert "output_validation" in event_types

    assert result.context is not None
    assert result.context["sections"][0]["name"] == "pinned"
    assert result.context["used_tokens"] <= result.context["budget_tokens"]

    assert any(record["tool"] == "env_probe" and record["decision"] == "allow" for record in result.governance)
    assert result.budget is not None and result.budget["used"]["tokens"] > 0
    assert result.validation is not None and result.validation["verdict"] == "allow"

    assert result.state_snapshot is not None
    assert Path(result.state_snapshot["path"]).exists()
    assert runtime.snapshots.load(result.task_id) is not None

    assert result.trace is not None
    assert {"runtime.run", "env.probe", "context.assemble", "output.validate", "state.snapshot"} <= set(
        result.trace["names"]
    )
    assert Path(result.trace["export"]).exists()
