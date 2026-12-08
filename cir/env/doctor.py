"""EnvDoctor: classify conflicts, query the experience graph, execute candidates."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from cir.env.snapshot import ConflictSignal


@dataclass
class Diagnosis:
    conflict: ConflictSignal
    candidates: list[dict[str, Any]] = field(default_factory=list)

    @property
    def best(self) -> dict[str, Any] | None:
        for candidate in self.candidates:
            if not candidate.get("negative"):
                return candidate
        return self.candidates[0] if self.candidates else None

    def to_dict(self) -> dict[str, Any]:
        return {"conflict": self.conflict.to_dict(), "candidates": [dict(c) for c in self.candidates]}


class EnvDoctor:
    """Wraps graph lookup so the orchestrator never guesses resolutions."""

    name = "EnvDoctor"

    def __init__(self, graph: Any) -> None:
        self.graph = graph

    def diagnose(self, conflict: ConflictSignal) -> Diagnosis:
        context = conflict.context
        candidates = self.graph.find_resolutions(
            env_key=context.get("env_key", conflict.key),
            env_version=context.get("env_version"),
            fingerprint=conflict.fingerprint,
        )
        return Diagnosis(conflict=conflict, candidates=candidates)

    def execute(self, candidate: dict[str, Any], simulated: bool = True) -> dict[str, Any]:
        """Execute a candidate resolution.

        The offline runtime simulates execution: a candidate is treated as
        successful when its historical success rate clears 0.5. A production
        deployment replaces this with the approved write channel (install
        commands, container rebuild, etc.) while keeping the same contract.
        """
        success_rate = float(candidate.get("success_rate", 0.0))
        success = success_rate >= 0.5 and not candidate.get("negative", False)
        return {
            "procedure": candidate.get("procedure", ""),
            "success": success,
            "exit_code": 0 if success else 1,
            "output": (
                f"simulated execution of `{candidate.get('procedure', '')}`"
                if simulated
                else candidate.get("procedure", "")
            ),
            "simulated": simulated,
            "executed_at": datetime.now(timezone.utc).isoformat(),
        }
