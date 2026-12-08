"""Budgeted context assembly.

Every piece of context has a priority and a token estimate. Pinned sections
(intent goal + hard facts) are never dropped; lower priority sections are
truncated or dropped when the budget is exhausted, and the packet records what
was lost so the decision is auditable.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_ASCII_WORD_RE = re.compile(r"[A-Za-z0-9_]+")

DEFAULT_SYSTEM_PROMPT = (
    "You are a coding agent. Pinned constraints and environment facts are "
    "authoritative; never contradict them or invent environment versions."
)


def estimate_tokens(text: str) -> int:
    """Deterministic, provider-agnostic token estimate (CJK chars + ASCII words)."""
    if not text:
        return 0
    cjk = len(_CJK_RE.findall(text))
    words = len(_ASCII_WORD_RE.findall(text))
    return max(1, cjk + words)


def _truncate(text: str, max_tokens: int) -> str:
    if max_tokens <= 0:
        return ""
    if estimate_tokens(text) <= max_tokens:
        return text
    # Binary search on character length so the *estimated* token count fits even
    # when long ASCII runs and CJK characters have very different densities.
    best = ""
    low, high = 0, len(text)
    while low <= high:
        mid = (low + high) // 2
        candidate = text[:mid].rstrip() + "…"
        if estimate_tokens(candidate) <= max_tokens:
            best = candidate
            low = mid + 1
        else:
            high = mid - 1
    return best


@dataclass
class ContextSection:
    name: str
    priority: int
    content: str
    pinned: bool = False
    tokens: int = 0
    truncated: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "priority": self.priority,
            "pinned": self.pinned,
            "tokens": self.tokens,
            "truncated": self.truncated,
        }


@dataclass
class ContextPacket:
    goal: str
    sections: list[ContextSection] = field(default_factory=list)
    messages: list[dict[str, str]] = field(default_factory=list)
    budget_tokens: int = 0
    used_tokens: int = 0
    dropped: list[str] = field(default_factory=list)

    @property
    def unused_tokens(self) -> int:
        return max(0, self.budget_tokens - self.used_tokens)

    def to_dict(self) -> dict[str, Any]:
        return {
            "goal": self.goal,
            "budget_tokens": self.budget_tokens,
            "used_tokens": self.used_tokens,
            "unused_tokens": self.unused_tokens,
            "sections": [section.to_dict() for section in self.sections],
            "dropped": list(self.dropped),
            "messages": list(self.messages),
        }

    def summary(self) -> dict[str, Any]:
        return {
            "budget_tokens": self.budget_tokens,
            "used_tokens": self.used_tokens,
            "unused_tokens": self.unused_tokens,
            "sections": [section.to_dict() for section in self.sections],
            "dropped": list(self.dropped),
        }


class ContextAssembler:
    def __init__(self, system_prompt: str = DEFAULT_SYSTEM_PROMPT, budget_tokens: int = 1200) -> None:
        self.system_prompt = system_prompt
        self.budget_tokens = budget_tokens

    def assemble(
        self,
        goal: str,
        hard_facts: list[dict[str, Any]] | None = None,
        cards: list[Any] | None = None,
        snapshot: dict[str, Any] | None = None,
        tool_results: list[dict[str, Any]] | None = None,
        l0_pointers: list[dict[str, Any]] | None = None,
        budget_tokens: int | None = None,
    ) -> ContextPacket:
        budget = budget_tokens or self.budget_tokens
        raw_sections: list[ContextSection] = []

        pinned_lines = [f"- {fact.get('content', fact)}" for fact in (hard_facts or [])]
        pinned_lines.insert(0, f"goal: {goal}")
        raw_sections.append(
            ContextSection(name="pinned", priority=0, content="\n".join(pinned_lines), pinned=True)
        )

        if snapshot:
            lines = [f"os: {snapshot.get('os', 'unknown')} ({snapshot.get('distro', '')})".strip()]
            for key, value in sorted((snapshot.get("versions") or {}).items()):
                lines.append(f"{key}: {value}")
            lines.extend(self._render_features(snapshot.get("features")))
            raw_sections.append(ContextSection(name="environment", priority=1, content="\n".join(lines)))

        card_lines = [self._render_card(card) for card in (cards or [])]
        card_lines = [line for line in card_lines if line]
        if card_lines:
            raw_sections.append(ContextSection(name="memory_cards", priority=2, content="\n".join(card_lines)))

        result_lines = [self._render_tool_result(result) for result in (tool_results or [])]
        result_lines = [line for line in result_lines if line]
        if result_lines:
            raw_sections.append(ContextSection(name="tool_results", priority=3, content="\n".join(result_lines)))

        pointer_lines = [
            f"- {pointer.get('card_id', '?')} -> {pointer.get('pointer', {})}" for pointer in (l0_pointers or [])
        ]
        if pointer_lines:
            raw_sections.append(ContextSection(name="l0_pointers", priority=4, content="\n".join(pointer_lines)))

        included: list[ContextSection] = []
        dropped: list[str] = []
        used = 0
        for section in sorted(raw_sections, key=lambda item: item.priority):
            section.tokens = estimate_tokens(section.content)
            remaining = budget - used
            if section.pinned:
                if section.tokens > remaining:
                    section.content = _truncate(section.content, remaining)
                    section.tokens = estimate_tokens(section.content)
                    section.truncated = True
                included.append(section)
                used += section.tokens
                continue
            if remaining <= 0:
                dropped.append(section.name)
                continue
            if section.tokens > remaining:
                section.content = _truncate(section.content, remaining)
                section.tokens = estimate_tokens(section.content)
                section.truncated = True
            if not section.content:
                dropped.append(section.name)
                continue
            included.append(section)
            used += section.tokens

        rendered = "\n\n".join(f"## {section.name}\n{section.content}" for section in included)
        messages = [
            {"role": "system", "content": self.system_prompt},
            {"role": "user", "content": rendered},
        ]
        return ContextPacket(
            goal=goal,
            sections=included,
            messages=messages,
            budget_tokens=budget,
            used_tokens=used,
            dropped=dropped,
        )

    @staticmethod
    def _render_features(payload: Any, limit: int = 12) -> list[str]:
        if not isinstance(payload, dict):
            return []
        features = payload.get("features")
        if not isinstance(features, dict):
            return []
        ranked: list[tuple[int, str, Any]] = []
        for key, meta in features.items():
            value = meta.get("value") if isinstance(meta, dict) else meta
            if value is None or isinstance(value, (dict, list)):
                continue
            if key.endswith((".sha256", ".bytes", ".lines", ".count")):
                continue
            if key.startswith("project.") or key == "package_manager":
                score = 0
            elif key.startswith("runtime.") and key.endswith(".major"):
                score = 1
            elif key.startswith("file.") and key.endswith(".present"):
                score = 2
            elif key.startswith("workspace."):
                score = 3
            else:
                continue
            ranked.append((score, key, value))
        ranked.sort(key=lambda item: (item[0], item[1]))
        return [f"{key}: {value}" for _, key, value in ranked[:limit]]

    @staticmethod
    def _render_card(card: Any) -> str:
        if isinstance(card, dict):
            payload = card.get("card", card)
            score = card.get("score")
            pointer = payload.get("l0_pointer", {})
            prefix = f"[{payload.get('card_id', '?')}"
            prefix += f" score={score}]" if score is not None else "]"
            return f"- {prefix} {payload.get('summary', '')} (l0: {pointer})"
        summary = getattr(card, "summary", "")
        card_id = getattr(card, "card_id", "?")
        pointer = getattr(card, "l0_pointer", {})
        return f"- [{card_id}] {summary} (l0: {pointer})"

    @staticmethod
    def _render_tool_result(result: dict[str, Any]) -> str:
        tool = result.get("tool", "?")
        if not result.get("ok", True):
            return f"- {tool}: ERROR {result.get('error')}"
        output = str(result.get("output", ""))
        if len(output) > 400:
            output = output[:400] + "…"
        return f"- {tool}: {output}"
