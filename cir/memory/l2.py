"""L2 AtomCards: distilled summaries that always carry an L0 pointer."""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cir.memory.l0 import Event

_ASCII_RE = re.compile(r"[a-z0-9_]+")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")


def tokenize(text: str) -> list[str]:
    """ASCII words plus CJK bigrams, enough for deterministic lexical routing."""
    lowered = text.lower()
    tokens = _ASCII_RE.findall(lowered)
    for chunk in _CJK_RE.findall(lowered):
        if len(chunk) == 1:
            tokens.append(chunk)
        else:
            tokens.extend(chunk[index : index + 2] for index in range(len(chunk) - 1))
    return tokens


def embed(text: str, dimension: int = 64) -> list[float]:
    """Hashed bag-of-tokens embedding with L2 normalization."""
    vector = [0.0] * dimension
    for token in tokenize(text):
        digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
        value = int.from_bytes(digest, "big")
        index = value % dimension
        sign = 1.0 if (value >> 8) & 1 else -1.0
        vector[index] += sign
    norm = math.sqrt(sum(item * item for item in vector))
    if norm == 0:
        return vector
    return [item / norm for item in vector]


def cosine(left: list[float], right: list[float]) -> float:
    if not left or not right:
        return 0.0
    return float(sum(a * b for a, b in zip(left, right)))


@dataclass
class AtomCard:
    card_id: str
    session_id: str
    task_id: str
    title: str
    summary: str
    keywords: list[str]
    l0_pointer: dict[str, Any]
    created_at: str
    embedding: list[float] = field(default_factory=list)
    kind: str = "atom_card"

    def to_dict(self) -> dict[str, Any]:
        return {
            "card_id": self.card_id,
            "session_id": self.session_id,
            "task_id": self.task_id,
            "title": self.title,
            "summary": self.summary,
            "keywords": list(self.keywords),
            "l0_pointer": dict(self.l0_pointer),
            "created_at": self.created_at,
            "embedding": list(self.embedding),
            "kind": self.kind,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "AtomCard":
        embedding = list(payload.get("embedding") or [])
        if not embedding:
            embedding = embed(f"{payload.get('title', '')} {payload.get('summary', '')}")
        return cls(
            card_id=str(payload["card_id"]),
            session_id=str(payload.get("session_id", "")),
            task_id=str(payload.get("task_id", "")),
            title=str(payload.get("title", "")),
            summary=str(payload.get("summary", "")),
            keywords=list(payload.get("keywords") or []),
            l0_pointer=dict(payload.get("l0_pointer") or {}),
            created_at=str(payload.get("created_at", "")),
            embedding=embedding,
            kind=str(payload.get("kind", "atom_card")),
        )


class L2Store:
    """Card store with optional JSON persistence."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else None
        self._cards: dict[str, AtomCard] = {}

    def add(self, card: AtomCard) -> AtomCard:
        self._cards[card.card_id] = card
        return card

    def get(self, card_id: str) -> AtomCard | None:
        return self._cards.get(card_id)

    def all(self) -> list[AtomCard]:
        return sorted(self._cards.values(), key=lambda card: card.created_at)

    def search(self, query: str, top_k: int = 5) -> list[tuple[AtomCard, float]]:
        query_vector = embed(query)
        scored = [(card, cosine(query_vector, card.embedding)) for card in self._cards.values()]
        scored.sort(key=lambda item: item[1], reverse=True)
        return scored[:top_k]

    def save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = [card.to_dict() for card in self.all()]
        self.path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def load(self) -> None:
        if self.path is None or not self.path.exists():
            return
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return
        for item in payload:
            card = AtomCard.from_dict(item)
            self._cards[card.card_id] = card


class AtomDistiller:
    """Extractive L0 -> L2 distillation.

    Summaries are compressed views; they never replace L0. Every card keeps the
    pointer needed to read the original events back.
    """

    def __init__(self, clock: Any | None = None) -> None:
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def distill(self, session_id: str, task_id: str, events: list[Event], pointer: dict[str, Any]) -> AtomCard:
        goal = ""
        parts: list[str] = []
        conflict_message = ""
        for event in events:
            payload = event.payload
            if event.type == "intent_received":
                goal = str(payload.get("goal", ""))
            elif event.type == "env_snapshot":
                versions = payload.get("versions") or {}
                rendered = ", ".join(f"{key}={value}" for key, value in versions.items())
                parts.append(f"环境: {rendered}")
            elif event.type == "conflict_detected":
                conflict_message = str(payload.get("message", ""))
                parts.append(f"冲突: {conflict_message}")
            elif event.type == "diagnosis":
                procedures = [str(item.get("procedure", "")) for item in payload.get("candidates", [])]
                if procedures:
                    parts.append("候选: " + ", ".join(procedures[:3]))
            elif event.type == "resolution_attempt" and payload.get("success"):
                parts.append(f"解决: {payload.get('procedure', '')}")
            elif event.type == "verification":
                parts.append(
                    f"验证: {payload.get('command', '')} exit={payload.get('exit_code')} passed={payload.get('passed')}"
                )
            elif event.type == "code_generated":
                parts.append(f"产出: {payload.get('artifact', '')}")
        title = conflict_message or goal or "coding episode"
        summary = "；".join(parts) or goal or "empty episode"
        keywords = list(dict.fromkeys(tokenize(f"{title} {summary}")))[:20]
        timestamp = self._clock()
        return AtomCard(
            card_id=f"card:{session_id}:{task_id}",
            session_id=session_id,
            task_id=task_id,
            title=title,
            summary=summary,
            keywords=keywords,
            l0_pointer=dict(pointer),
            created_at=timestamp.isoformat() if hasattr(timestamp, "isoformat") else str(timestamp),
            embedding=embed(f"{title} {summary} {' '.join(keywords)}"),
        )
