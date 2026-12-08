"""Environment feature extraction.

Persist *feature values* and evidence fingerprints, never raw file contents or
full stdout. Raw text is useful inside a single probe call, but storing it in
L0 / snapshots leaks secrets, bloats state and makes later retrieval expensive.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

EXTRACTOR_VERSION = "cir-features/v1"

_VERSION_RE = re.compile(r"(\d+(?:\.\d+)*)")
_PY_NAME_RE = re.compile(r'^\s*name\s*=\s*"([^"]+)"', re.MULTILINE)
_PY_REQUIRES_RE = re.compile(r'^\s*requires-python\s*=\s*"([^"]+)"', re.MULTILINE)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", str(text)).strip("_").lower() or "item"


def fingerprint_text(text: str) -> dict[str, Any]:
    """Evidence metadata that can be stored without storing the text itself."""
    encoded = (text or "").encode("utf-8")
    return {
        "sha256": hashlib.sha256(encoded).hexdigest(),
        "bytes": len(encoded),
        "lines": len((text or "").splitlines()),
    }


@dataclass
class Feature:
    key: str
    value: Any
    kind: str
    source: str
    confidence: float = 1.0
    evidence: str = ""
    observed_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "value": self.value,
            "kind": self.kind,
            "source": self.source,
            "confidence": round(self.confidence, 4),
            "evidence": self.evidence,
            "observed_at": self.observed_at,
        }


@dataclass
class FeatureSet:
    extractor: str = EXTRACTOR_VERSION
    observed_at: str = field(default_factory=_now)
    features: dict[str, Feature] = field(default_factory=dict)

    def add(
        self,
        key: str,
        value: Any,
        kind: str,
        source: str,
        confidence: float = 1.0,
        evidence: str = "",
    ) -> None:
        if value is None:
            return
        self.features[key] = Feature(
            key=key,
            value=value,
            kind=kind,
            source=source,
            confidence=confidence,
            evidence=evidence,
            observed_at=self.observed_at,
        )

    def get(self, key: str, default: Any = None) -> Any:
        feature = self.features.get(key)
        return feature.value if feature is not None else default

    def to_dict(self) -> dict[str, Any]:
        return {
            "extractor": self.extractor,
            "observed_at": self.observed_at,
            "features": {key: feature.to_dict() for key, feature in self.features.items()},
        }


def extract_features(snapshot: Any) -> FeatureSet:
    """Derive stable, low-token features from an ``EnvSnapshot``."""
    fs = FeatureSet()
    fs.add("os.system", snapshot.os, "string", "probe:system")
    fs.add("os.kernel", snapshot.kernel, "string", "probe:system")
    fs.add("os.distro", snapshot.distro, "string", "probe:system")

    for key, value in (snapshot.versions or {}).items():
        text = str(value)
        fs.add(f"runtime.{_slug(key)}.version", text, "version", "probe:version")
        match = _VERSION_RE.search(text)
        if match:
            fs.add(f"runtime.{_slug(key)}.major", match.group(1).split(".")[0], "string", "derived")

    files: dict[str, str] = dict(snapshot.files or {})
    for name, content in files.items():
        slug = _slug(name)
        meta = fingerprint_text(content)
        fs.add(f"file.{slug}.present", bool(content), "boolean", "probe:file")
        fs.add(f"file.{slug}.bytes", meta["bytes"], "number", "probe:file")
        if content:
            fs.add(f"file.{slug}.sha256", meta["sha256"], "hash", "probe:file")

    for manager, entries in (snapshot.packages or {}).items():
        if isinstance(entries, (list, tuple, set)):
            fs.add(f"packages.{_slug(manager)}.count", len(entries), "number", "probe:packages")
        elif isinstance(entries, dict):
            fs.add(f"packages.{_slug(manager)}.count", len(entries), "number", "probe:packages")

    if snapshot.paths.get("workspace"):
        fs.add("workspace.path", str(snapshot.paths["workspace"]), "string", "probe:paths")

    _extract_project_features(fs, files)
    _extract_package_manager(fs, files)
    _extract_output_features(fs, snapshot.outputs or {})
    return fs


def _extract_project_features(fs: FeatureSet, files: dict[str, str]) -> None:
    package_json = files.get("package.json", "")
    if package_json:
        try:
            data = json.loads(package_json)
        except (json.JSONDecodeError, TypeError):
            fs.add("project.package_json_valid", False, "boolean", "file:package.json")
        else:
            fs.add("project.package_json_valid", True, "boolean", "file:package.json")
            fs.add("project.name", data.get("name"), "string", "file:package.json")
            fs.add("project.version", data.get("version"), "string", "file:package.json")
            fs.add("project.dependencies", len(data.get("dependencies") or {}), "number", "file:package.json")
            fs.add(
                "project.dev_dependencies",
                len(data.get("devDependencies") or {}),
                "number",
                "file:package.json",
            )
            engines = data.get("engines") or {}
            fs.add("project.node_engine", engines.get("node"), "version_range", "file:package.json")
            scripts = data.get("scripts") or {}
            fs.add("project.test_script", scripts.get("test"), "string", "file:package.json")

    pyproject = files.get("pyproject.toml", "")
    if pyproject:
        name = _PY_NAME_RE.search(pyproject)
        requires = _PY_REQUIRES_RE.search(pyproject)
        fs.add("project.name", name.group(1) if name else None, "string", "file:pyproject.toml")
        fs.add(
            "project.python_requirement",
            requires.group(1) if requires else None,
            "version_range",
            "file:pyproject.toml",
        )

    requirements = files.get("requirements.txt", "")
    if requirements:
        dependencies = [line for line in requirements.splitlines() if line.strip() and not line.strip().startswith("#")]
        fs.add("project.dependencies", len(dependencies), "number", "file:requirements.txt")


def _extract_package_manager(fs: FeatureSet, files: dict[str, str]) -> None:
    manager: str | None = None
    package_json = files.get("package.json", "")
    if package_json:
        try:
            declared = json.loads(package_json).get("packageManager")
        except (json.JSONDecodeError, TypeError):
            declared = None
        if isinstance(declared, str) and declared:
            manager = declared.split("@", 1)[0]

    for lockfile, name in (("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"), ("package-lock.json", "npm")):
        if manager is None and files.get(lockfile):
            manager = name
    if manager is None and package_json:
        manager = "npm"
    if manager is None and (files.get("pyproject.toml") or files.get("requirements.txt")):
        manager = "pip"
    if manager:
        fs.add("package_manager", manager, "string", "derived")

    test_script = fs.get("project.test_script")
    if test_script:
        fs.add("project.test_command", f"{manager or 'npm'} test", "string", "derived")
    elif files.get("pyproject.toml") or files.get("requirements.txt"):
        fs.add("project.test_command", "python3 -m pytest -q", "string", "derived")


def _extract_output_features(fs: FeatureSet, outputs: dict[str, str]) -> None:
    for command, output in outputs.items():
        slug = _slug(command)
        meta = fingerprint_text(output)
        fs.add(f"command.{slug}.present", bool(output), "boolean", "probe:output")
        fs.add(f"command.{slug}.lines", meta["lines"], "number", "probe:output")
        fs.add(f"command.{slug}.bytes", meta["bytes"], "number", "probe:output")
        if output:
            fs.add(f"command.{slug}.sha256", meta["sha256"], "hash", "probe:output")
