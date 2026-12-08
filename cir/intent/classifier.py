"""Scenario classification: pure Q&A vs environment operation vs complex task."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from cir.intent.model import Intent

_ENV_KEYWORDS = (
    "版本",
    "version",
    "环境",
    "安装",
    "install",
    "setup",
    "初始化",
    "升级",
    "upgrade",
    "依赖",
    "dependency",
    "编译",
    "build",
)
_QA_KEYWORDS = ("是什么", "为什么", "解释", "explain", "what is", "how does", "区别")


class Scenario(str, Enum):
    QA = "qa"
    ENV_OP = "env_op"
    COMPLEX_TASK = "complex_task"


@dataclass
class Classification:
    scenario: Scenario
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"scenario": self.scenario.value, "reasons": list(self.reasons)}


def classify(intent: Intent) -> Classification:
    """Deterministic routing into the three coding scenarios."""
    goal = intent.goal.lower()
    has_probes = bool(intent.probes.commands or intent.probes.files)
    has_constraints = bool(intent.constraints)
    env_hit = any(keyword in goal for keyword in _ENV_KEYWORDS)
    qa_hit = any(keyword in goal for keyword in _QA_KEYWORDS)

    if has_constraints and has_probes:
        if env_hit:
            return Classification(Scenario.ENV_OP, ["constraints present", "probes present", "environment keyword in goal"])
        return Classification(Scenario.COMPLEX_TASK, ["constraints present", "probes present", "no explicit environment keyword"])
    if qa_hit and not has_probes:
        return Classification(Scenario.QA, ["question-like goal", "no probes"])
    if has_probes:
        return Classification(Scenario.ENV_OP, ["probes present"])
    return Classification(Scenario.QA, ["no constraints and no probes"])
