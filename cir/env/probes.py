"""Read-only environment probes.

Probes never mutate the environment. Commands and config files are allowlisted;
anything that would install or upgrade must go through the approved write path.
"""

from __future__ import annotations

import os
import platform
import re
import shlex
import subprocess
from pathlib import Path
from typing import Any

from cir.errors import ProbeNotAllowed
from cir.intent.model import ProbeSpec

COMMAND_ALLOWLIST = {
    "uname -a",
    "uname",
    "node --version",
    "npm --version",
    "python --version",
    "python3 --version",
    "pip list",
    "pip3 list",
    "ls",
}

CONFIG_FILE_ALLOWLIST = {
    "package.json",
    "pyproject.toml",
    "requirements.txt",
    ".nvmrc",
    ".python-version",
    "Dockerfile",
    "go.mod",
    "Cargo.toml",
    "pom.xml",
    "build.gradle",
}

_VERSION_COMMANDS = {
    "node --version": "node",
    "npm --version": "npm",
    "python --version": "python",
    "python3 --version": "python",
}


class RealProbeRunner:
    """Runs allowlisted read-only probes against the real machine."""

    def __init__(self, cwd: str | Path | None = None, timeout: int = 5) -> None:
        self.cwd = Path(cwd or os.getcwd()).resolve()
        self.timeout = timeout

    def run(self, command: str) -> str:
        if command not in COMMAND_ALLOWLIST:
            raise ProbeNotAllowed(f"read-only probe allowlist rejects command: {command!r}")
        try:
            completed = subprocess.run(
                shlex.split(command),
                cwd=self.cwd,
                capture_output=True,
                text=True,
                timeout=self.timeout,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return ""
        return (completed.stdout or completed.stderr or "").strip()

    def read_file(self, name: str) -> str:
        basename = os.path.basename(name)
        if basename not in CONFIG_FILE_ALLOWLIST:
            raise ProbeNotAllowed(f"config file allowlist rejects: {name!r}")
        path = (self.cwd / basename).resolve()
        if self.cwd not in path.parents:
            raise ProbeNotAllowed(f"config file escapes workspace: {name!r}")
        if not path.is_file():
            return ""
        return path.read_text(encoding="utf-8", errors="replace")[:20000]

    def system_info(self) -> dict[str, str]:
        return {
            "os": platform.system(),
            "kernel": platform.release(),
            "distro": platform.platform(),
        }

    def versions(self) -> dict[str, str]:
        return {}

    def packages(self) -> dict[str, Any]:
        return {}

    def paths(self) -> dict[str, str]:
        return {"workspace": str(self.cwd)}


class FixtureProbeRunner:
    """Deterministic probe runner backed by a YAML fixture (used for demos/tests)."""

    def __init__(self, fixture: dict[str, Any]) -> None:
        self.fixture = fixture

    def run(self, command: str) -> str:
        value = self.fixture.get("commands", {}).get(command, "")
        return str(value)

    def read_file(self, name: str) -> str:
        value = self.fixture.get("files", {}).get(os.path.basename(name), "")
        return str(value)

    def system_info(self) -> dict[str, str]:
        return {key: str(value) for key, value in self.fixture.get("system", {}).items()}

    def versions(self) -> dict[str, str]:
        return {key: str(value) for key, value in self.fixture.get("versions", {}).items()}

    def packages(self) -> dict[str, Any]:
        return dict(self.fixture.get("packages", {}))

    def paths(self) -> dict[str, str]:
        return {key: str(value) for key, value in self.fixture.get("paths", {}).items()}


def _parse_versions(outputs: dict[str, str]) -> dict[str, str]:
    versions: dict[str, str] = {}
    for command, key in _VERSION_COMMANDS.items():
        output = outputs.get(command, "").strip()
        if not output:
            continue
        match = re.search(r"(\d+(?:\.\d+)*)", output)
        if match:
            versions[key] = match.group(1)
    return versions


def collect_probe_outputs(runner: Any, spec: ProbeSpec) -> tuple[dict[str, str], dict[str, str]]:
    outputs = {command: runner.run(command) for command in spec.commands}
    files = {name: runner.read_file(name) for name in spec.files}
    return outputs, files


def normalize_versions(snapshot: dict[str, Any]) -> dict[str, str]:
    return {str(key): str(value) for key, value in snapshot.get("versions", {}).items()}
