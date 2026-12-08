"""Tool governance for one task.

The governor combines four independent policies before a tool runs:

1. the intent's ``allowed_actions`` (read / write / deny lists),
2. the calling agent's tool whitelist,
3. destructive-command and path-escape checks,
4. write approval.

Every decision is appended to an in-memory audit trail (and to JSONL when an
audit directory is configured), so a run can be explained after the fact.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from cir.governance.patterns import scan_dangerous

ALLOW = "allow"
DENY = "deny"
REQUIRE_APPROVAL = "require_approval"

_PATH_KEYS = ("path", "file", "target", "dest", "destination")
_COMMAND_KEYS = ("command", "cmd", "script")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class PolicyDecision:
    tool: str
    category: str
    decision: str
    reason: str
    policy: str
    agent: str | None = None
    at: str = field(default_factory=_now)

    @property
    def allowed(self) -> bool:
        return self.decision == ALLOW

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool": self.tool,
            "category": self.category,
            "decision": self.decision,
            "reason": self.reason,
            "policy": self.policy,
            "agent": self.agent,
            "at": self.at,
        }


class ToolGovernor:
    def __init__(
        self,
        allowed_actions: dict[str, list[str]] | None = None,
        agent_tools: dict[str, list[str]] | None = None,
        workspace_root: str | Path | None = None,
        audit_dir: str | Path | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.allowed_actions: dict[str, list[str]] = {"read": [], "write": [], "deny": []}
        self.agent_tools: dict[str, list[str]] = dict(agent_tools or {})
        self.workspace_root = Path(workspace_root).resolve() if workspace_root else None
        self.audit_dir = Path(audit_dir) if audit_dir else None
        self.task_id: str | None = None
        self._clock = clock or _now
        self._records: list[dict[str, Any]] = []
        if allowed_actions:
            self.configure(allowed_actions=allowed_actions)

    def _stamp(self) -> str:
        value = self._clock()
        return value.isoformat() if hasattr(value, "isoformat") else str(value)

    # -- configuration -----------------------------------------------------
    def configure(
        self,
        allowed_actions: dict[str, list[str]] | None = None,
        agent_tools: dict[str, list[str]] | None = None,
        workspace_root: str | Path | None = None,
    ) -> None:
        if allowed_actions is not None:
            self.allowed_actions = {
                group: list(allowed_actions.get(group, [])) for group in ("read", "write", "deny")
            }
        if agent_tools is not None:
            self.agent_tools = {name: list(tools) for name, tools in agent_tools.items()}
        if workspace_root is not None:
            self.workspace_root = Path(workspace_root).resolve()

    def begin(self, task_id: str) -> None:
        self.task_id = task_id
        self._records = []

    # -- decisions ---------------------------------------------------------
    def evaluate(
        self,
        tool: str,
        category: str = "read",
        args: dict[str, Any] | None = None,
        agent: str | None = None,
    ) -> PolicyDecision:
        args = args or {}
        decision = self._evaluate(tool, category, args, agent)
        self._record(decision)
        return decision

    def resolve(self, decision: PolicyDecision, approved: bool, reason: str | None = None) -> PolicyDecision:
        """Turn a ``require_approval`` decision into allow/deny."""
        if decision.decision != REQUIRE_APPROVAL:
            return decision
        resolved = PolicyDecision(
            tool=decision.tool,
            category=decision.category,
            decision=ALLOW if approved else DENY,
            reason=reason or ("approval granted" if approved else "approval refused"),
            policy="approval_channel",
            agent=decision.agent,
            at=self._stamp(),
        )
        self._record(resolved)
        return resolved

    def record_approval(self, procedure: str, approved: bool, channel: str, reason: str = "") -> PolicyDecision:
        decision = PolicyDecision(
            tool=procedure,
            category="write",
            decision=ALLOW if approved else DENY,
            reason=reason or channel,
            policy="approval_channel",
            at=self._stamp(),
        )
        self._record(decision)
        return decision

    # -- internals ---------------------------------------------------------
    def _evaluate(self, tool: str, category: str, args: dict[str, Any], agent: str | None) -> PolicyDecision:
        if tool in self.allowed_actions.get("deny", []):
            return PolicyDecision(tool, category, DENY, "tool is on the intent deny list", "deny_list", agent, self._stamp())

        command_text = " ".join(str(args.get(key, "")) for key in _COMMAND_KEYS if args.get(key))
        findings = scan_dangerous(command_text)
        if findings:
            label, matched = findings[0]
            return PolicyDecision(
                tool, category, DENY, f"dangerous command detected ({label}): {matched}", "dangerous_command", agent, self._stamp()
            )

        for key in _PATH_KEYS:
            value = args.get(key)
            if not value:
                continue
            resolved = Path(str(value))
            if not resolved.is_absolute():
                base = self.workspace_root or Path.cwd()
                resolved = base / resolved
            resolved = resolved.resolve()
            root = self.workspace_root or Path.cwd()
            if root != resolved and root not in resolved.parents:
                return PolicyDecision(
                    tool, category, DENY, f"path escapes workspace: {resolved}", "path_escape", agent, self._stamp()
                )

        if category not in ("read", "write"):
            return PolicyDecision(tool, category, DENY, f"unknown tool category: {category}", "unknown_category", agent, self._stamp())

        if tool not in self.allowed_actions.get(category, []):
            return PolicyDecision(
                tool,
                category,
                DENY,
                f"tool '{tool}' is not in allowed_actions.{category}",
                "intent_allowed_actions",
                agent,
                self._stamp(),
            )

        if agent and agent in self.agent_tools and tool not in self.agent_tools[agent]:
            return PolicyDecision(
                tool,
                category,
                DENY,
                f"tool '{tool}' is not whitelisted for agent {agent}",
                "agent_tool_whitelist",
                agent,
                self._stamp(),
            )

        if category == "write":
            return PolicyDecision(
                tool, category, REQUIRE_APPROVAL, "write tools require approval", "write_approval", agent, self._stamp()
            )

        return PolicyDecision(tool, category, ALLOW, "allowed by intent policy", "intent_allowed_actions", agent, self._stamp())

    def _record(self, decision: PolicyDecision) -> None:
        payload = {**decision.to_dict(), "task_id": self.task_id}
        self._records.append(payload)
        if self.audit_dir is not None:
            self.audit_dir.mkdir(parents=True, exist_ok=True)
            path = self.audit_dir / "tool_policy.jsonl"
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(payload, ensure_ascii=False) + "\n")

    # -- reads -------------------------------------------------------------
    def audit(self) -> list[dict[str, Any]]:
        return [dict(record) for record in self._records]

    def stats(self) -> dict[str, int]:
        counts = {ALLOW: 0, DENY: 0, REQUIRE_APPROVAL: 0}
        for record in self._records:
            counts[record["decision"]] = counts.get(record["decision"], 0) + 1
        return counts
