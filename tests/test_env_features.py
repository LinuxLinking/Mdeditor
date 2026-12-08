"""Environment perception stores feature values and evidence fingerprints."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from cir.env.probes import FixtureProbeRunner
from cir.env.snapshot import build_snapshot
from cir.intent.model import ProbeSpec
from cir.runtime.orchestrator import CodingIntentRuntime

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def intent():
    from cir.intent.loader import load_intent

    return load_intent(ROOT / "intents" / "example_coding_intent.yaml")


@pytest.fixture()
def fixture14():
    return yaml.safe_load((ROOT / "fixtures" / "node14.yaml").read_text(encoding="utf-8"))


@pytest.fixture()
def runtime(tmp_path):
    instance = CodingIntentRuntime(state_dir=tmp_path / "state", project_root=ROOT, reset=True)
    yield instance
    instance.close()


def _snapshot(fixture14):
    spec = ProbeSpec(
        mode="read_only",
        commands=("uname -a", "node --version", "npm --version", "ls"),
        files=("package.json",),
    )
    return build_snapshot(FixtureProbeRunner(fixture14), spec, "feature-session")


def test_feature_extraction_records_values_and_fingerprints(fixture14):
    record = _snapshot(fixture14).to_dict()
    features = record["features"]["features"]

    assert features["project.name"]["value"] == "project-x"
    assert features["project.test_command"]["value"] == "npm test"
    assert features["project.test_script"]["value"] == "jest"
    assert features["package_manager"]["value"] == "npm"
    assert features["runtime.node.major"]["value"] == "14"
    assert features["file.package_json.present"]["value"] is True

    # Raw file/stdout text must not be persisted; only fingerprints remain.
    assert "files" not in record and "outputs" not in record
    raw = json.dumps(record["raw_artifacts"], ensure_ascii=False)
    assert "jest" not in raw
    assert "project-x" not in raw
    assert "v14.21.3" not in raw
    assert record["raw_artifacts"]["files"]["package.json"]["bytes"] > 0
    assert record["raw_artifacts"]["outputs"]["node --version"]["sha256"]


def test_l0_env_snapshot_is_feature_based(runtime, intent, fixture14):
    result = runtime.run(intent, "feature-run", fixture14)
    env_event = next(event for event in result.events if event["type"] == "env_snapshot")
    payload = env_event["payload"]

    assert "features" in payload
    assert "files" not in payload and "outputs" not in payload
    assert "project-x" in json.dumps(payload["features"], ensure_ascii=False)

    raw = json.dumps(payload["raw_artifacts"], ensure_ascii=False)
    assert "jest" not in raw
    assert "project-x" not in raw


def test_context_uses_extracted_features(runtime, intent, fixture14):
    result = runtime.run(intent, "feature-context", fixture14)
    content = result.context["messages"][1]["content"]

    assert "package_manager: npm" in content
    assert "project.test_command: npm test" in content
    assert "runtime.node.major: 14" in content
    assert '"scripts"' not in content
