"""Token / cost / wall-clock / tool-call budgets plus a token-bucket limiter."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable

_LIMIT_ATTR = {
    "tokens": "max_tokens",
    "cost": "max_cost_usd",
    "tool_calls": "max_tool_calls",
    "wall_seconds": "max_wall_seconds",
}


@dataclass
class Budget:
    max_tokens: int = 200_000
    max_cost_usd: float = 1.0
    max_tool_calls: int = 200
    max_wall_seconds: float = 900.0
    cost_per_1k_tokens: float = 0.002

    def to_dict(self) -> dict[str, Any]:
        return {
            "max_tokens": self.max_tokens,
            "max_cost_usd": self.max_cost_usd,
            "max_tool_calls": self.max_tool_calls,
            "max_wall_seconds": self.max_wall_seconds,
            "cost_per_1k_tokens": self.cost_per_1k_tokens,
        }


@dataclass
class BudgetDecision:
    kind: str
    requested: float
    allowed: bool
    used: float
    limit: float
    remaining: float
    reason: str = ""
    degraded: bool = False
    rate_limited: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "requested": self.requested,
            "allowed": self.allowed,
            "used": self.used,
            "limit": self.limit,
            "remaining": self.remaining,
            "reason": self.reason,
            "degraded": self.degraded,
            "rate_limited": self.rate_limited,
        }


class TokenBucket:
    def __init__(self, capacity: float, refill_per_second: float, clock: Callable[[], float] | None = None) -> None:
        self.capacity = float(capacity)
        self.refill_per_second = float(refill_per_second)
        self._clock = clock or time.monotonic
        self.tokens = float(capacity)
        self._last = self._clock()

    def _refill(self) -> None:
        now = self._clock()
        elapsed = max(0.0, now - self._last)
        self.tokens = min(self.capacity, self.tokens + elapsed * self.refill_per_second)
        self._last = now

    def try_acquire(self, amount: float = 1.0) -> bool:
        self._refill()
        if self.tokens >= amount:
            self.tokens -= amount
            return True
        return False

    def reset(self) -> None:
        self.tokens = self.capacity
        self._last = self._clock()

    def to_dict(self) -> dict[str, Any]:
        self._refill()
        return {
            "capacity": self.capacity,
            "refill_per_second": self.refill_per_second,
            "tokens": round(self.tokens, 3),
        }


class BudgetLedger:
    """One ledger per task run.

    Charges are checked *before* the work is admitted: exceeding a hard limit
    returns ``allowed=False`` with ``degraded=True`` so the caller can fall back
    to a cheaper path instead of overspending.
    """

    def __init__(
        self,
        budget: Budget | None = None,
        rate_per_second: float = 50.0,
        burst: float = 50.0,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.budget = budget or Budget()
        self._clock = clock or time.monotonic
        self.bucket = TokenBucket(burst, rate_per_second, clock=self._clock)
        self.used: dict[str, float] = {kind: 0.0 for kind in _LIMIT_ATTR}
        self.charges: list[dict[str, Any]] = []
        self._started = self._clock()

    def begin(self) -> None:
        self.used = {kind: 0.0 for kind in _LIMIT_ATTR}
        self.charges = []
        self.bucket.reset()
        self._started = self._clock()

    def charge(self, kind: str, amount: float = 1.0, meta: dict[str, Any] | None = None) -> BudgetDecision:
        if kind not in _LIMIT_ATTR:
            raise ValueError(f"unknown budget kind: {kind}")
        amount = float(amount)
        rate_limited = False
        if kind == "tool_calls" and not self.bucket.try_acquire(amount):
            rate_limited = True
        self.used[kind] = self.used.get(kind, 0.0) + amount
        if kind == "tokens":
            self.used["cost"] = self.used.get("cost", 0.0) + amount / 1000.0 * self.budget.cost_per_1k_tokens

        limit = float(getattr(self.budget, _LIMIT_ATTR[kind]))
        used = self.used[kind]
        remaining = max(0.0, limit - used)
        allowed = used <= limit and not rate_limited
        reason = ""
        if rate_limited:
            reason = "tool-call rate limit exceeded"
        elif used > limit:
            reason = f"{kind} budget exceeded ({used:.2f} > {limit:.2f})"
        decision = BudgetDecision(
            kind=kind,
            requested=amount,
            allowed=allowed,
            used=used,
            limit=limit,
            remaining=remaining,
            reason=reason,
            degraded=not allowed,
            rate_limited=rate_limited,
        )
        self.charges.append({**decision.to_dict(), "meta": dict(meta or {})})
        if len(self.charges) > 200:
            self.charges = self.charges[-200:]
        return decision

    def remaining(self, kind: str) -> float:
        limit = float(getattr(self.budget, _LIMIT_ATTR[kind]))
        return max(0.0, limit - self.used.get(kind, 0.0))

    def snapshot(self) -> dict[str, Any]:
        return {
            "budget": self.budget.to_dict(),
            "used": {kind: round(value, 4) for kind, value in self.used.items()},
            "remaining": {kind: round(self.remaining(kind), 4) for kind in _LIMIT_ATTR},
            "bucket": self.bucket.to_dict(),
            "degraded": any(not charge["allowed"] for charge in self.charges),
            "charges": list(self.charges[-20:]),
        }
