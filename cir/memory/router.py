"""Routing recall: lexical + vector + time decay, with pinned hard facts.

Hard facts (user constraints, environment baselines) never decay and are always
injected. L2 cards are only used to locate an episode; details are read back
from L0 before being treated as truth.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from cir.memory.l0 import Event, EventLog
from cir.memory.l2 import AtomCard, L2Store, cosine, embed, tokenize
from cir.versioning import compare_versions


def _as_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


@dataclass
class RoutedCard:
    card: AtomCard
    score: float
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "card": self.card.to_dict(),
            "score": round(self.score, 4),
            "reasons": list(self.reasons),
        }


@dataclass
class RoutingResult:
    query: str
    cards: list[RoutedCard] = field(default_factory=list)
    hard_facts: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "cards": [card.to_dict() for card in self.cards],
            "hard_facts": [dict(fact) for fact in self.hard_facts],
        }


@dataclass
class GroundedResult:
    key: str
    claimed_value: str | None
    l0_value: str | None
    consistent: bool
    source: str = "L0"
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "claimed_value": self.claimed_value,
            "l0_value": self.l0_value,
            "consistent": self.consistent,
            "source": self.source,
            "evidence": dict(self.evidence),
        }


class MemoryRouter:
    def __init__(
        self,
        l2: L2Store,
        l0: EventLog,
        facts: Any | None = None,
        store: Any | None = None,
        half_life_days: float = 30.0,
        clock: Any | None = None,
    ) -> None:
        self.l2 = l2
        self.l0 = l0
        self.facts = facts
        self.store = store
        self.half_life_days = half_life_days
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def route(
        self,
        query: str,
        hard_facts: list[str] | None = None,
        task_id: str | None = None,
        top_k: int = 3,
        turn: int | None = None,
    ) -> RoutingResult:
        query_tokens = set(tokenize(query))
        query_vector = embed(query)
        now = self._clock()
        routed: list[RoutedCard] = []
        for card in self.l2.all():
            overlap = len(query_tokens & set(card.keywords)) / max(1, len(query_tokens))
            similarity = max(0.0, cosine(query_vector, card.embedding))
            try:
                age_days = max(0.0, (now - _as_datetime(card.created_at)).total_seconds() / 86400.0)
            except (ValueError, TypeError):
                age_days = 0.0
            decay = 0.5 ** (age_days / self.half_life_days)
            score = 0.45 * overlap + 0.35 * similarity + 0.20 * decay
            routed.append(
                RoutedCard(
                    card=card,
                    score=score,
                    reasons=[
                        f"keyword_overlap={overlap:.3f}",
                        f"vector_similarity={similarity:.3f}",
                        f"decay={decay:.3f}",
                    ],
                )
            )
        routed.sort(key=lambda item: item.score, reverse=True)

        pinned: list[dict[str, Any]] = []
        if self.facts is not None:
            for fact in self.facts.active_facts(task_id):
                pinned.append(
                    {
                        "fact_id": fact["fact_id"],
                        "fact_type": fact["fact_type"],
                        "content": fact["content"],
                        "version": fact["version"],
                        "score": 1.0,
                        "reason": "hard_fact_no_decay",
                    }
                )
        for value in hard_facts or []:
            pinned.append({"content": value, "score": 1.0, "reason": "declared_hard_fact"})

        result = RoutingResult(query=query, cards=routed[:top_k], hard_facts=pinned)
        if self.store is not None and turn is not None:
            key = f"recall:{turn}"
            self.store.rpush(key, result.to_dict())
            self.store.expire(key, 3600)
        return result

    def open_detail(self, card: AtomCard) -> list[Event]:
        """Read the raw L0 events behind a card."""
        return self.l0.read_pointer(card.l0_pointer)

    def ground_claim(self, card: AtomCard, key: str, claimed_value: str | None = None) -> GroundedResult:
        """Ground a card claim in L0; conflicts always resolve in favour of L0."""
        evidence: dict[str, Any] = {}
        actual: str | None = None
        for event in reversed(self.open_detail(card)):
            if event.type == "env_snapshot":
                actual = (event.payload.get("versions") or {}).get(key)
                evidence = event.to_dict()
                break
        if actual is None:
            return GroundedResult(
                key=key,
                claimed_value=claimed_value,
                l0_value=None,
                consistent=claimed_value is None,
                evidence=evidence,
            )
        consistent = True
        if claimed_value is not None:
            try:
                consistent = compare_versions(actual, claimed_value) == 0
            except ValueError:
                consistent = str(actual).strip() == str(claimed_value).strip()
        return GroundedResult(
            key=key,
            claimed_value=claimed_value,
            l0_value=actual,
            consistent=consistent,
            evidence=evidence,
        )
