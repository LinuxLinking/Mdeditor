"""Task state snapshots for pause / resume.

A snapshot captures the plan, approvals, tool results, memory pointers and a
workspace manifest. Loading it later reports workspace drift instead of
silently resuming on top of changed files.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_SLUG_RE = re.compile(r"[^A-Za-z0-9_.-]+")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class TaskSnapshot:
    task_id: str
    session_id: str
    label: str = "checkpoint"
    phase: str = "running"
    plan: dict[str, Any] = field(default_factory=dict)
    approvals: list[dict[str, Any]] = field(default_factory=list)
    tool_results: list[dict[str, Any]] = field(default_factory=list)
    l0_pointer: dict[str, Any] = field(default_factory=dict)
    l2_card_id: str | None = None
    workspace: list[dict[str, Any]] = field(default_factory=list)
    budget: dict[str, Any] = field(default_factory=dict)
    snapshot_id: str = ""
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "snapshot_id": self.snapshot_id,
            "task_id": self.task_id,
            "session_id": self.session_id,
            "label": self.label,
            "phase": self.phase,
            "plan": dict(self.plan),
            "approvals": [dict(item) for item in self.approvals],
            "tool_results": [dict(item) for item in self.tool_results],
            "l0_pointer": dict(self.l0_pointer),
            "l2_card_id": self.l2_card_id,
            "workspace": [dict(item) for item in self.workspace],
            "budget": dict(self.budget),
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "TaskSnapshot":
        return cls(
            task_id=str(payload["task_id"]),
            session_id=str(payload.get("session_id", "")),
            label=str(payload.get("label", "checkpoint")),
            phase=str(payload.get("phase", "running")),
            plan=dict(payload.get("plan") or {}),
            approvals=list(payload.get("approvals") or []),
            tool_results=list(payload.get("tool_results") or []),
            l0_pointer=dict(payload.get("l0_pointer") or {}),
            l2_card_id=payload.get("l2_card_id"),
            workspace=list(payload.get("workspace") or []),
            budget=dict(payload.get("budget") or {}),
            snapshot_id=str(payload.get("snapshot_id", "")),
            created_at=str(payload.get("created_at", "")),
        )

    def summary(self) -> dict[str, Any]:
        return {
            "snapshot_id": self.snapshot_id,
            "task_id": self.task_id,
            "session_id": self.session_id,
            "phase": self.phase,
            "files": len(self.workspace),
            "tool_results": len(self.tool_results),
            "created_at": self.created_at,
        }


class TaskSnapshotStore:
    def __init__(self, directory: str | Path) -> None:
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)

    def save(self, snapshot: TaskSnapshot) -> Path:
        slug = self._slug(snapshot.task_id)
        if not snapshot.snapshot_id:
            snapshot.snapshot_id = f"snap-{slug}-{len(self._files(slug)) + 1:03d}"
        if not snapshot.created_at:
            snapshot.created_at = _now()
        path = self.directory / f"{slug}--{snapshot.snapshot_id}.json"
        path.write_text(json.dumps(snapshot.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def load(self, task_id: str) -> TaskSnapshot | None:
        files = self._files(self._slug(task_id))
        if not files:
            return None
        return self._read(files[-1])

    def load_by_id(self, snapshot_id: str) -> TaskSnapshot | None:
        for path in sorted(self.directory.glob("*.json")):
            payload = self._payload(path)
            if payload and payload.get("snapshot_id") == snapshot_id:
                return TaskSnapshot.from_dict(payload)
        return None

    def list(self) -> list[dict[str, Any]]:
        summaries: list[dict[str, Any]] = []
        for path in sorted(self.directory.glob("*.json")):
            payload = self._payload(path)
            if payload:
                summaries.append(TaskSnapshot.from_dict(payload).summary())
        return summaries

    def manifest(self, root: str | Path) -> list[dict[str, Any]]:
        base = Path(root)
        if not base.exists():
            return []
        entries: list[dict[str, Any]] = []
        for path in sorted(base.rglob("*")):
            if not path.is_file():
                continue
            data = path.read_bytes()
            entries.append(
                {
                    "path": str(path.relative_to(base)),
                    "size": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                }
            )
        return entries

    def diff_workspace(self, snapshot: TaskSnapshot, root: str | Path) -> dict[str, list[str]]:
        before = {entry["path"]: entry["sha256"] for entry in snapshot.workspace}
        after = {entry["path"]: entry["sha256"] for entry in self.manifest(root)}
        return {
            "added": sorted(set(after) - set(before)),
            "removed": sorted(set(before) - set(after)),
            "modified": sorted(path for path in set(before) & set(after) if before[path] != after[path]),
        }

    def resume(self, task_id: str, workspace_root: str | Path | None = None) -> dict[str, Any] | None:
        snapshot = self.load(task_id)
        if snapshot is None:
            return None
        drift = self.diff_workspace(snapshot, workspace_root) if workspace_root is not None else {
            "added": [],
            "removed": [],
            "modified": [],
        }
        clean = not any(drift.values())
        return {
            "snapshot": snapshot.to_dict(),
            "workspace_drift": drift,
            "can_resume": clean,
        }

    # -- internals ---------------------------------------------------------
    @staticmethod
    def _slug(task_id: str) -> str:
        return _SLUG_RE.sub("_", task_id).strip("_") or "task"

    def _files(self, slug: str) -> list[Path]:
        return sorted(self.directory.glob(f"{slug}--*.json"))

    @staticmethod
    def _payload(path: Path) -> dict[str, Any] | None:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return None
        return payload if isinstance(payload, dict) else None

    def _read(self, path: Path) -> TaskSnapshot | None:
        payload = self._payload(path)
        return TaskSnapshot.from_dict(payload) if payload else None
