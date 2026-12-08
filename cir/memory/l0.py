"""L0 episodic event log: append-only JSONL per session."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_name(session_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", session_id) or "session"


@dataclass
class Event:
    seq: int
    ts: str
    session_id: str
    task_id: str
    type: str
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "ts": self.ts,
            "session_id": self.session_id,
            "task_id": self.task_id,
            "type": self.type,
            "payload": dict(self.payload),
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "Event":
        return cls(
            seq=int(payload["seq"]),
            ts=str(payload.get("ts", "")),
            session_id=str(payload.get("session_id", "")),
            task_id=str(payload.get("task_id", "")),
            type=str(payload.get("type", "")),
            payload=dict(payload.get("payload") or {}),
        )


class EventLog:
    """Raw event storage. Nothing is summarized or dropped here."""

    def __init__(self, directory: str | Path, clock: Any | None = None) -> None:
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def path_for(self, session_id: str) -> Path:
        return self.directory / f"{_safe_name(session_id)}.jsonl"

    def read(self, session_id: str) -> list[Event]:
        path = self.path_for(session_id)
        if not path.exists():
            return []
        events: list[Event] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                events.append(Event.from_dict(json.loads(line)))
            except (json.JSONDecodeError, KeyError, ValueError):
                continue
        return events

    def append(
        self,
        session_id: str,
        task_id: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
    ) -> Event:
        events = self.read(session_id)
        seq = events[-1].seq + 1 if events else 1
        timestamp = self._clock()
        event = Event(
            seq=seq,
            ts=timestamp.isoformat() if hasattr(timestamp, "isoformat") else str(timestamp),
            session_id=session_id,
            task_id=task_id,
            type=event_type,
            payload=dict(payload or {}),
        )
        path = self.path_for(session_id)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event.to_dict(), ensure_ascii=False) + "\n")
        return event

    def sessions(self) -> list[str]:
        return sorted(path.stem for path in self.directory.glob("*.jsonl"))

    def pointer(self, session_id: str, events: list[Event]) -> dict[str, Any]:
        return {
            "session_id": session_id,
            "from_seq": events[0].seq if events else 0,
            "to_seq": events[-1].seq if events else 0,
            "path": str(self.path_for(session_id)),
        }

    def read_pointer(self, pointer: dict[str, Any]) -> list[Event]:
        session_id = str(pointer.get("session_id", ""))
        if not session_id:
            return []
        start = int(pointer.get("from_seq", 0))
        end = int(pointer.get("to_seq", 0))
        return [event for event in self.read(session_id) if start <= event.seq <= end]
