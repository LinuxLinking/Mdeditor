"""Environment snapshots and constraint evaluation."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from cir.env.features import extract_features, fingerprint_text
from cir.intent.model import Constraint, ProbeSpec
from cir.versioning import major_version, requirement_fingerprint, satisfies


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class EnvSnapshot:
    session_id: str
    os: str = ""
    kernel: str = ""
    distro: str = ""
    versions: dict[str, str] = field(default_factory=dict)
    packages: dict[str, Any] = field(default_factory=dict)
    files: dict[str, str] = field(default_factory=dict)
    paths: dict[str, str] = field(default_factory=dict)
    outputs: dict[str, str] = field(default_factory=dict)
    probe_commands: list[str] = field(default_factory=list)
    created_at: str = field(default_factory=_now)
    features: dict[str, Any] = field(default_factory=dict)
    raw_artifacts: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Persist feature values plus evidence fingerprints, not raw text."""
        return {
            "session_id": self.session_id,
            "os": self.os,
            "kernel": self.kernel,
            "distro": self.distro,
            "versions": dict(self.versions),
            "packages": dict(self.packages),
            "paths": dict(self.paths),
            "probe_commands": list(self.probe_commands),
            "created_at": self.created_at,
            "features": dict(self.features),
            "raw_artifacts": dict(self.raw_artifacts),
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "EnvSnapshot":
        return cls(
            session_id=str(payload.get("session_id", "")),
            os=str(payload.get("os", "")),
            kernel=str(payload.get("kernel", "")),
            distro=str(payload.get("distro", "")),
            versions={str(k): str(v) for k, v in (payload.get("versions") or {}).items()},
            packages=dict(payload.get("packages") or {}),
            files={str(k): str(v) for k, v in (payload.get("files") or {}).items() if isinstance(v, str)},
            paths={str(k): str(v) for k, v in (payload.get("paths") or {}).items()},
            outputs={str(k): str(v) for k, v in (payload.get("outputs") or {}).items() if isinstance(v, str)},
            probe_commands=list(payload.get("probe_commands") or []),
            created_at=str(payload.get("created_at") or _now()),
            features=dict(payload.get("features") or {}),
            raw_artifacts=dict(payload.get("raw_artifacts") or {}),
        )


@dataclass
class ConflictSignal:
    signal_id: str
    kind: str
    key: str
    expected: str
    actual: str | None
    message: str
    fingerprint: str
    detected_at: str = field(default_factory=_now)
    context: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "signal_id": self.signal_id,
            "kind": self.kind,
            "key": self.key,
            "expected": self.expected,
            "actual": self.actual,
            "message": self.message,
            "fingerprint": self.fingerprint,
            "detected_at": self.detected_at,
            "context": dict(self.context),
        }


VERSION_CONFLICT = "VERSION_CONFLICT"
MISSING_ENV_FACT = "MISSING_ENV_FACT"


def build_snapshot(runner: Any, spec: ProbeSpec, session_id: str) -> EnvSnapshot:
    """Execute the probes and build a structured snapshot."""
    from cir.env.probes import collect_probe_outputs, _parse_versions

    outputs, files = collect_probe_outputs(runner, spec)
    system = runner.system_info()
    versions = dict(runner.versions())
    for key, value in _parse_versions(outputs).items():
        versions.setdefault(key, value)
    snapshot = EnvSnapshot(
        session_id=session_id,
        os=system.get("os", ""),
        kernel=system.get("kernel", ""),
        distro=system.get("distro", ""),
        versions=versions,
        packages=runner.packages(),
        files=files,
        paths=runner.paths(),
        outputs=outputs,
        probe_commands=list(spec.commands),
    )
    snapshot.features = extract_features(snapshot).to_dict()
    snapshot.raw_artifacts = {
        "files": {name: fingerprint_text(content) for name, content in files.items()},
        "outputs": {command: fingerprint_text(output) for command, output in outputs.items()},
    }
    return snapshot


def evaluate_constraints(snapshot: EnvSnapshot, constraints: list[Constraint]) -> list[ConflictSignal]:
    """Compare the snapshot against declared constraints (read-only check)."""
    conflicts: list[ConflictSignal] = []
    for constraint in constraints:
        fingerprint = requirement_fingerprint(constraint.key, constraint.op, constraint.value)
        actual = snapshot.versions.get(constraint.key)
        expected = f"{constraint.op}{constraint.value}"
        if actual is None:
            conflicts.append(
                ConflictSignal(
                    signal_id=f"csig:{fingerprint}:missing",
                    kind=MISSING_ENV_FACT,
                    key=constraint.key,
                    expected=expected,
                    actual=None,
                    message=f"环境探测未提供 {constraint.key} 版本，无法满足 {expected}",
                    fingerprint=fingerprint,
                    context={
                        "env_key": constraint.key,
                        "env_version": None,
                        "requirement": constraint.requirement,
                        "expected": expected,
                    },
                )
            )
            continue
        if not satisfies(actual, constraint.op, constraint.value):
            conflicts.append(
                ConflictSignal(
                    signal_id=f"csig:{fingerprint}:{major_version(actual)}",
                    kind=VERSION_CONFLICT,
                    key=constraint.key,
                    expected=expected,
                    actual=actual,
                    message=f"{constraint.key} 实际版本 {actual} 不满足要求 {expected}",
                    fingerprint=fingerprint,
                    context={
                        "env_key": constraint.key,
                        "env_version": major_version(actual),
                        "actual": actual,
                        "requirement": constraint.requirement,
                        "expected": expected,
                    },
                )
            )
    return conflicts
