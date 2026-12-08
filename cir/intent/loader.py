"""Intent DSL loading and validation.

The JSON Schema in ``schemas/intent.schema.json`` is the contract; this module
implements the same rules without requiring a third-party validator so the
runtime stays dependency-light.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from cir.errors import IntentValidationError
from cir.intent.model import Constraint, Intent, ProbeSpec

ALLOWED_OPS = {">=", "<=", "==", "!=", ">", "<"}
ALLOWED_FACT_TYPES = {"constraint", "env_baseline", "user_pref"}
ALLOWED_ACTIONS = {
    "read": {"env_probe", "file_read", "graph_query", "memory_recall"},
    "write": {"run_command", "install_package", "edit_file", "resolution_apply"},
    "deny": {"delete_repo", "force_push", "drop_database"},
}
REQUIRED_TOP_LEVEL = ("api_version", "intent_id", "goal", "constraints", "env_probes", "allowed_actions")


def _require(condition: bool, message: str, errors: list[str]) -> None:
    if not condition:
        errors.append(message)


def validate_document(document: dict[str, Any]) -> None:
    """Validate a raw intent document and raise on the first batch of errors."""
    errors: list[str] = []
    _require(isinstance(document, dict), "intent document must be a mapping", errors)
    if errors:
        raise IntentValidationError("; ".join(errors))

    for key in REQUIRED_TOP_LEVEL:
        _require(key in document, f"missing required field: {key}", errors)

    _require(document.get("api_version") == "cir/v1", "api_version must be 'cir/v1'", errors)
    _require(isinstance(document.get("intent_id"), str) and bool(document.get("intent_id")), "intent_id must be a non-empty string", errors)
    _require(isinstance(document.get("goal"), str) and bool(document.get("goal").strip()), "goal must be a non-empty string", errors)

    constraints = document.get("constraints")
    _require(isinstance(constraints, list) and bool(constraints), "constraints must be a non-empty list", errors)
    if isinstance(constraints, list):
        for index, item in enumerate(constraints):
            prefix = f"constraints[{index}]"
            _require(isinstance(item, dict), f"{prefix} must be a mapping", errors)
            if not isinstance(item, dict):
                continue
            _require(isinstance(item.get("key"), str) and bool(item.get("key")), f"{prefix}.key must be a non-empty string", errors)
            _require(item.get("op") in ALLOWED_OPS, f"{prefix}.op must be one of {sorted(ALLOWED_OPS)}", errors)
            _require(isinstance(item.get("value"), str) and bool(item.get("value")), f"{prefix}.value must be a non-empty string", errors)
            _require(item.get("fact_type", "env_baseline") in ALLOWED_FACT_TYPES, f"{prefix}.fact_type is invalid", errors)

    probes = document.get("env_probes")
    _require(isinstance(probes, dict), "env_probes must be a mapping", errors)
    if isinstance(probes, dict):
        _require(probes.get("mode") == "read_only", "env_probes.mode must be 'read_only'", errors)
        for field in ("commands", "files"):
            value = probes.get(field)
            _require(isinstance(value, list) and all(isinstance(v, str) for v in value or []), f"env_probes.{field} must be a list of strings", errors)

    actions = document.get("allowed_actions")
    _require(isinstance(actions, dict), "allowed_actions must be a mapping", errors)
    if isinstance(actions, dict):
        for group in ("read", "write", "deny"):
            _require(isinstance(actions.get(group), list), f"allowed_actions.{group} must be a list", errors)
            for value in actions.get(group, []) or []:
                _require(value in ALLOWED_ACTIONS[group], f"unknown action '{value}' in allowed_actions.{group}", errors)

    verification = document.get("verification")
    if verification is not None:
        _require(isinstance(verification, dict), "verification must be a mapping", errors)
        if isinstance(verification, dict):
            _require(isinstance(verification.get("command"), str) and bool(verification.get("command")), "verification.command must be a non-empty string", errors)
            _require(isinstance(verification.get("expect_exit_code"), int), "verification.expect_exit_code must be an integer", errors)

    if errors:
        raise IntentValidationError("; ".join(errors))


def _build_intent(document: dict[str, Any]) -> Intent:
    probes = document["env_probes"]
    constraints = [
        Constraint(
            key=item["key"],
            op=item["op"],
            value=item["value"],
            fact_type=item.get("fact_type", "env_baseline"),
        )
        for item in document["constraints"]
    ]
    return Intent(
        api_version=document["api_version"],
        intent_id=document["intent_id"],
        goal=document["goal"],
        constraints=constraints,
        probes=ProbeSpec(
            mode=probes["mode"],
            commands=tuple(probes.get("commands", [])),
            files=tuple(probes.get("files", [])),
        ),
        allowed_actions={group: list(document["allowed_actions"].get(group, [])) for group in ("read", "write", "deny")},
        verification=dict(document.get("verification") or {}),
        routing=dict(document.get("routing") or {}),
        memory=dict(document.get("memory") or {}),
        llm_intent=dict(document.get("llm_intent") or {}),
        scenario_hint=document.get("scenario", "auto"),
        raw=dict(document),
    )


def intent_from_dict(document: dict[str, Any]) -> Intent:
    validate_document(document)
    return _build_intent(document)


def load_intent(path: str | Path) -> Intent:
    """Load and validate an intent YAML file."""
    raw = Path(path).read_text(encoding="utf-8")
    document = yaml.safe_load(raw)
    if not isinstance(document, dict):
        raise IntentValidationError(f"intent file {path} must contain a mapping")
    return intent_from_dict(document)
