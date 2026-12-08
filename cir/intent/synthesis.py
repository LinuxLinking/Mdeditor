"""LLM-Intent synthesis.

A planning model no longer just answers a question: it emits a structured
intent draft (constraints, plan, assumptions, candidates, confidence and a
reasoning trace). This module turns that draft into the same validated Intent
contract the executor runs under, so the planner's chain of thought becomes a
governed runtime input instead of prompt text.

``RuleBasedPlanner`` is the deterministic offline reference implementation of
``PlannerPort``. A real high-reasoning / low-token model adapter only needs to
return the same ``IntentDraft`` shape.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from cir.intent.loader import intent_from_dict
from cir.intent.model import Intent
from cir.versioning import satisfies

_HARD_FACT_RE = re.compile(r"^\s*([A-Za-z0-9_.-]+)\s*(>=|<=|==|!=|>|<)\s*([A-Za-z0-9_.\-]+)\s*$")

_ECOSYSTEMS: tuple[dict[str, Any], ...] = (
    {
        "name": "node",
        "keywords": ("node", "npm", "javascript", "typescript", "jest", "vite", "前端"),
        "constraints": [{"key": "node", "op": ">=", "value": "18.0.0", "fact_type": "env_baseline"}],
        "commands": ["uname -a", "node --version", "npm --version", "ls"],
        "files": ["package.json"],
        "verification": "npm test",
        "package_manager": "npm",
        "candidates": [
            {"procedure": "nvm install 18 && nvm use 18", "confidence": 0.92, "reason": "项目级版本隔离，可回滚"},
            {"procedure": "apt-get install nodejs", "confidence": 0.55, "reason": "系统级安装，影响面较大"},
        ],
    },
    {
        "name": "python",
        "keywords": ("python", "pip", "pytest", "django", "flask", "fastapi"),
        "constraints": [{"key": "python", "op": ">=", "value": "3.10.0", "fact_type": "env_baseline"}],
        "commands": ["uname -a", "python3 --version", "ls"],
        "files": ["pyproject.toml", "requirements.txt"],
        "verification": "python3 -m pytest -q",
        "package_manager": "pip",
        "candidates": [
            {"procedure": "pyenv install 3.11 && pyenv local 3.11", "confidence": 0.90, "reason": "项目级版本隔离，可回滚"},
            {"procedure": "apt-get install python3.11", "confidence": 0.58, "reason": "系统级安装，影响面较大"},
        ],
    },
)

_DEFAULT_ECOSYSTEM = _ECOSYSTEMS[1]


@dataclass
class IntentDraft:
    intent_id: str
    goal: str
    constraints: list[dict[str, str]]
    probes: dict[str, list[str]]
    allowed_actions: dict[str, list[str]]
    verification: dict[str, Any]
    routing: dict[str, Any]
    memory: dict[str, Any]
    assumptions: list[str] = field(default_factory=list)
    reasoning: list[dict[str, Any]] = field(default_factory=list)
    candidates: list[dict[str, Any]] = field(default_factory=list)
    confidence: float = 0.5
    risk: str = ""
    planner: str = "RuleBasedPlanner"
    observed: dict[str, Any] = field(default_factory=dict)

    def metadata(self) -> dict[str, Any]:
        return {
            "planner": self.planner,
            "confidence": round(self.confidence, 4),
            "assumptions": list(self.assumptions),
            "reasoning": [dict(step) for step in self.reasoning],
            "candidates": [dict(candidate) for candidate in self.candidates],
            "risk": self.risk,
            "observed": dict(self.observed),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "intent_id": self.intent_id,
            "goal": self.goal,
            "constraints": [dict(item) for item in self.constraints],
            "probes": {key: list(value) for key, value in self.probes.items()},
            "allowed_actions": {key: list(value) for key, value in self.allowed_actions.items()},
            "verification": dict(self.verification),
            "routing": dict(self.routing),
            "memory": dict(self.memory),
            **self.metadata(),
        }

    def to_document(self) -> dict[str, Any]:
        return {
            "api_version": "cir/v1",
            "intent_id": self.intent_id,
            "goal": self.goal,
            "scenario": "coding",
            "constraints": [dict(item) for item in self.constraints],
            "env_probes": {
                "mode": "read_only",
                "commands": list(self.probes.get("commands", [])),
                "files": list(self.probes.get("files", [])),
            },
            "allowed_actions": {key: list(value) for key, value in self.allowed_actions.items()},
            "verification": dict(self.verification),
            "routing": dict(self.routing),
            "memory": dict(self.memory),
            "llm_intent": self.metadata(),
        }


@dataclass
class SynthesisResult:
    intent: Intent
    draft: IntentDraft
    snapshot: dict[str, Any] | None = None
    token_estimate: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {**self.draft.to_dict(), "token_estimate": self.token_estimate}

    def summary(self) -> dict[str, Any]:
        return {
            "intent_id": self.intent.intent_id,
            "planner": self.draft.planner,
            "confidence": round(self.draft.confidence, 4),
            "reasoning_steps": len(self.draft.reasoning),
            "assumptions": len(self.draft.assumptions),
            "candidates": len(self.draft.candidates),
            "risk": self.draft.risk,
            "token_estimate": self.token_estimate,
        }


@runtime_checkable
class PlannerPort(Protocol):
    """Contract for a planning model (high reasoning, few tokens)."""

    name: str

    def propose(
        self,
        goal: str,
        hard_facts: list[Any] | None = None,
        memory: list[dict[str, Any]] | None = None,
    ) -> IntentDraft: ...


def synthesize_intent(draft: IntentDraft) -> Intent:
    """Validate the draft and compile it into the executor's Intent contract."""
    return intent_from_dict(draft.to_document())


class RuleBasedPlanner:
    """Deterministic offline planner used by the demo and tests."""

    name = "RuleBasedPlanner"

    def propose(
        self,
        goal: str,
        hard_facts: list[Any] | None = None,
        memory: list[dict[str, Any]] | None = None,
    ) -> IntentDraft:
        lowered = goal.lower()
        ecosystem, matched = self._detect_ecosystem(lowered)
        constraints = self._constraints(ecosystem, hard_facts or [])
        verification = str(ecosystem["verification"])
        candidates = [
            {**candidate, "source": "planner_memory" if memory else "planner_prior"}
            for candidate in ecosystem["candidates"]
        ]
        confidence = 0.86 + (0.05 if memory else 0.0)
        if ecosystem is _DEFAULT_ECOSYSTEM and not matched:
            confidence = 0.58

        fingerprints = [f"{item['key']}{item['op']}{item['value']}" for item in constraints]
        reasoning = [
            {"step": 1, "summary": f"解析目标：{goal}"},
            {
                "step": 2,
                "summary": (
                    f"识别技术栈：{ecosystem['name']}（命中 {matched}）"
                    if matched
                    else f"未识别明确技术栈，按 {ecosystem['name']} 基线规划"
                ),
            },
            {"step": 3, "summary": f"提取硬约束：{', '.join(fingerprints)}"},
            {
                "step": 4,
                "summary": f"选择只读探测 {len(ecosystem['commands'])} 条，验收命令为 {verification}",
            },
            {
                "step": 5,
                "summary": f"参考经验摘要 {len(memory or [])} 条，生成候选修复 {len(candidates)} 个",
            },
            {
                "step": 6,
                "summary": "输出 intent 契约：允许读取与受控写入，破坏性动作进入 deny",
            },
        ]
        assumptions = [
            f"执行模型使用 {ecosystem['package_manager']} 作为包管理器",
            f"验收命令为 {verification}，退出码必须为 0",
            "环境版本以只读探测与 L0 事实为唯一来源",
            "任何修复动作必须经过审批通道",
        ]

        return IntentDraft(
            intent_id=f"synth-{hashlib.sha1(goal.encode('utf-8')).hexdigest()[:8]}",
            goal=goal,
            constraints=constraints,
            probes={"commands": list(ecosystem["commands"]), "files": list(ecosystem["files"])},
            allowed_actions={
                "read": ["env_probe", "file_read", "graph_query", "memory_recall"],
                "write": ["run_command", "install_package", "edit_file", "resolution_apply"],
                "deny": ["delete_repo", "force_push", "drop_database"],
            },
            verification={"command": verification, "expect_exit_code": 0},
            routing={"prefer": ["EnvDoctor", "CodeWriter", "TestRunner"]},
            memory={"hard_facts": [f"constraint:{item['key']}" for item in constraints]},
            assumptions=assumptions,
            reasoning=reasoning,
            candidates=candidates,
            confidence=confidence,
        )

    def observe(self, draft: IntentDraft, snapshot: dict[str, Any]) -> IntentDraft:
        """Fold the read-only environment observation into the reasoning trace."""
        versions = {str(key): str(value) for key, value in (snapshot.get("versions") or {}).items()}
        observations: list[str] = []
        risks: list[str] = []
        for constraint in draft.constraints:
            key = constraint["key"]
            actual = versions.get(key)
            requirement = f"{constraint['op']}{constraint['value']}"
            if actual is None:
                observations.append(f"{key} 未返回版本，需在诊断阶段补探")
                risks.append(f"{key} 版本未知")
                continue
            try:
                consistent = satisfies(actual, constraint["op"], constraint["value"])
            except ValueError:
                consistent = str(actual).strip() == str(constraint["value"]).strip()
            if consistent:
                observations.append(f"{key}={actual} 满足 {requirement}")
            else:
                observations.append(f"{key}={actual} 不满足 {requirement}")
                risks.append(f"{key} 实际 {actual} 不满足 {requirement}")

        draft.observed = versions
        draft.risk = "；".join(risks)
        draft.reasoning.append(
            {
                "step": len(draft.reasoning) + 1,
                "summary": "环境观测：" + ("；".join(observations) if observations else "无可用版本事实"),
            }
        )
        if risks:
            draft.reasoning.append(
                {
                    "step": len(draft.reasoning) + 1,
                    "summary": "预判执行路径：先冲突诊断，再经审批执行 resolution_apply 并复验",
                }
            )
            draft.confidence = min(0.97, draft.confidence + 0.02)
        return draft

    # -- internals ---------------------------------------------------------
    @staticmethod
    def _detect_ecosystem(lowered: str) -> tuple[dict[str, Any], list[str]]:
        best: tuple[int, dict[str, Any], list[str]] | None = None
        for ecosystem in _ECOSYSTEMS:
            matched = [keyword for keyword in ecosystem["keywords"] if keyword in lowered]
            if matched and (best is None or len(matched) > len(best[2])):
                best = (len(matched), ecosystem, matched)
        if best is None:
            return _DEFAULT_ECOSYSTEM, []
        return best[1], best[2]

    @staticmethod
    def _constraints(ecosystem: dict[str, Any], hard_facts: list[Any]) -> list[dict[str, str]]:
        by_key: dict[str, dict[str, str]] = {}
        for item in hard_facts:
            parsed = RuleBasedPlanner._parse_hard_fact(item)
            if parsed:
                by_key[parsed["key"]] = parsed
        for item in ecosystem["constraints"]:
            by_key.setdefault(item["key"], dict(item))
        return list(by_key.values())

    @staticmethod
    def _parse_hard_fact(item: Any) -> dict[str, str] | None:
        if isinstance(item, dict):
            key, op, value = item.get("key"), item.get("op"), item.get("value")
            if key and op and value:
                return {"key": str(key), "op": str(op), "value": str(value), "fact_type": "env_baseline"}
            return None
        match = _HARD_FACT_RE.match(str(item))
        if not match:
            return None
        key, op, value = match.groups()
        return {"key": key, "op": op, "value": value, "fact_type": "env_baseline"}
