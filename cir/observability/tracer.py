"""Minimal trace/span instrumentation with JSONL export.

The runtime wraps each phase in a span. Spans carry a trace id, parent id,
duration and arbitrary attributes, which is enough to reconstruct the run tree
in any log viewer without pulling in an external tracing SDK.
"""

from __future__ import annotations

import json
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

OK = "ok"
ERROR = "error"


def _now(clock: Callable[[], datetime]) -> str:
    return clock().isoformat()


@dataclass
class Span:
    trace_id: str
    span_id: str
    name: str
    parent_id: str | None = None
    start_time: str = ""
    end_time: str = ""
    duration_ms: float = 0.0
    status: str = OK
    attributes: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    events: list[dict[str, Any]] = field(default_factory=list)

    def set_attribute(self, key: str, value: Any) -> None:
        self.attributes[key] = value

    def add_event(self, name: str, **attributes: Any) -> None:
        self.events.append({"name": name, "attributes": attributes})

    def to_dict(self) -> dict[str, Any]:
        return {
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "parent_id": self.parent_id,
            "name": self.name,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "duration_ms": round(self.duration_ms, 3),
            "status": self.status,
            "attributes": dict(self.attributes),
            "error": self.error,
            "events": list(self.events),
        }


class Tracer:
    def __init__(
        self,
        export_dir: str | Path | None = None,
        clock: Callable[[], datetime] | None = None,
        enabled: bool = True,
    ) -> None:
        self.export_dir = Path(export_dir) if export_dir else None
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self.enabled = enabled
        self._trace_id: str | None = None
        self._traces: dict[str, list[Span]] = {}
        self._trace_names: dict[str, str] = {}
        self._stack: list[Span] = []
        self._seq = 0

    @property
    def trace_id(self) -> str | None:
        return self._trace_id

    def new_trace(self, name: str = "trace") -> str:
        self._trace_id = f"trace-{uuid.uuid4().hex[:12]}"
        self._traces[self._trace_id] = []
        self._trace_names = {self._trace_id: name}
        self._stack = []
        self._seq = 0
        return self._trace_id

    def _next_span_id(self) -> str:
        self._seq += 1
        return f"span-{self._seq:04d}"

    @contextmanager
    def span(self, name: str, **attributes: Any) -> Iterator[Span]:
        if not self.enabled or self._trace_id is None:
            span = Span(trace_id=self._trace_id or "disabled", span_id="", name=name)
            yield span
            return
        parent = self._stack[-1].span_id if self._stack else None
        span = Span(
            trace_id=self._trace_id,
            span_id=self._next_span_id(),
            name=name,
            parent_id=parent,
            start_time=_now(self._clock),
            attributes=dict(attributes),
        )
        start = time.perf_counter()
        self._stack.append(span)
        try:
            yield span
        except Exception as exc:
            span.status = ERROR
            span.error = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            self._stack.pop()
            span.duration_ms = (time.perf_counter() - start) * 1000.0
            span.end_time = _now(self._clock)
            self._traces.setdefault(span.trace_id, []).append(span)

    def spans(self, trace_id: str | None = None) -> list[Span]:
        target = trace_id or self._trace_id
        return list(self._traces.get(target or "", []))

    def export(self, trace_id: str | None = None) -> Path | None:
        target = trace_id or self._trace_id
        if not self.enabled or not target or self.export_dir is None:
            return None
        self.export_dir.mkdir(parents=True, exist_ok=True)
        path = self.export_dir / f"{target}.jsonl"
        spans = sorted(self._traces.get(target, []), key=lambda span: span.span_id)
        with path.open("w", encoding="utf-8") as handle:
            for span in spans:
                handle.write(json.dumps(span.to_dict(), ensure_ascii=False) + "\n")
        return path

    def summary(self, trace_id: str | None = None) -> dict[str, Any]:
        target = trace_id or self._trace_id
        spans = self.spans(target)
        return {
            "trace_id": target,
            "name": self._trace_names.get(target or "", ""),
            "span_count": len(spans),
            "names": [span.name for span in spans],
            "errors": [span.name for span in spans if span.status == ERROR],
        }
