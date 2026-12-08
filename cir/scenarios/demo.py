"""End-to-end acceptance demo (offline, deterministic)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from cir.intent.loader import load_intent
from cir.runtime.orchestrator import CodingIntentRuntime


def _harness_is_domain_free(project_root: Path) -> bool:
    source = (project_root / "cir" / "runtime" / "local_harness.py").read_text(encoding="utf-8").lower()
    forbidden = ("nvm", "neo4j", "redis", "env_snapshot", "node --version")
    return not any(token in source for token in forbidden)


def run_demo(state_dir: str | Path = ".cir/state", reset: bool = True, project_root: str | Path | None = None) -> int:
    root = Path(project_root or Path(__file__).resolve().parents[2])
    intent = load_intent(root / "intents" / "example_coding_intent.yaml")
    fixture: dict[str, Any] = yaml.safe_load((root / "fixtures" / "node14.yaml").read_text(encoding="utf-8"))
    runtime = CodingIntentRuntime(state_dir=state_dir, project_root=root, reset=reset)
    checks: list[tuple[str, bool, str]] = []

    def record(name: str, ok: bool, detail: str = "") -> None:
        checks.append((name, bool(ok), detail))

    try:
        first = runtime.run(intent, "session-1", fixture)
        event_types = [event["type"] for event in first.events]
        record(
            "环境感知在代码生成之前输出结构化冲突",
            bool(first.conflicts) and "conflict_detected" in event_types and "code_generated" not in event_types,
            f"conflicts={len(first.conflicts)} events={event_types}",
        )
        candidates = (first.diagnosis or {}).get("candidates", [])
        record(
            "冲突诊断返回至少 2 个图谱候选方案",
            len(candidates) >= 2,
            " / ".join(f"{c['procedure']}({c['confidence']})" for c in candidates),
        )
        record(
            "候选方案执行并通过自我验证",
            bool(first.selected_resolution) and bool((first.verification or {}).get("passed")),
            f"selected={first.selected_resolution['procedure'] if first.selected_resolution else None}",
        )

        second = runtime.run(intent, "session-2", fixture)
        consolidated_edges = [edge for edge in runtime.graph.edges if edge.props.get("source") == "consolidated"]
        record(
            "两个独立任务解决后固化出 Resolution 边",
            bool(second.consolidated) and bool(consolidated_edges) and int(consolidated_edges[0].props.get("observed", 0)) >= 2,
            f"edge={consolidated_edges[0].id if consolidated_edges else None} observed={consolidated_edges[0].props.get('observed') if consolidated_edges else 0}",
        )

        third = runtime.run(intent, "session-3", fixture)
        third_candidates = (third.diagnosis or {}).get("candidates", [])
        record(
            "第三个任务直接检索到固化方案",
            any(candidate.get("source") == "consolidated" for candidate in third_candidates),
            " / ".join(f"{c['procedure']}[{c['source']}]" for c in third_candidates),
        )

        routing = runtime.router.route("node 版本冲突 如何解决", top_k=3, turn=1)
        record(
            "L2 路由跨会话召回历史 Episode",
            len(routing.cards) >= 1,
            f"hits={len(routing.cards)} top={routing.cards[0].card.session_id if routing.cards else None}",
        )
        top_card = routing.cards[0].card if routing.cards else None
        detail_events = runtime.router.open_detail(top_card) if top_card else []
        record(
            "命中 L2 后回读 L0 原文",
            bool(detail_events) and any(event.type == "env_snapshot" for event in detail_events),
            f"l0_events={len(detail_events)}",
        )
        grounded = runtime.router.ground_claim(top_card, "node", "18.0.0") if top_card else None
        record(
            "错误摘要与 L0 冲突时以 L0 为准",
            grounded is not None and not grounded.consistent and str(grounded.l0_value).lstrip("v").startswith("14"),
            f"claimed=18 l0={grounded.l0_value if grounded else None}",
        )

        record(
            "探测插件卸载后无副作用残留",
            first.effects_active == 0 and runtime.harness.effects.active_count == 0 and runtime.store.keys("env:*") == [],
            f"effects={runtime.harness.effects.active_count} keys={runtime.store.keys('env:*')}",
        )

        fact_v1 = runtime.facts.add_fact("demo-facts", "env_baseline", {"node": ">=18"})
        fact_v2 = runtime.facts.add_fact("demo-facts", "env_baseline", {"node": ">=20"})
        active_facts = runtime.facts.active_facts("demo-facts")
        history = runtime.facts.history("demo-facts")
        record(
            "结构化事实保留版本链且只读取 active",
            fact_v1["version"] == 1
            and fact_v2["version"] == 2
            and fact_v2["parent_version_id"] == fact_v1["fact_id"]
            and len(active_facts) == 1
            and len(history) == 2,
            f"versions={[row['version'] for row in history]} active={len(active_facts)}",
        )

        record(
            "Harness 适配层不包含 Coding 领域逻辑",
            _harness_is_domain_free(root),
            "local_harness.py 仅处理工具/钩子/副作用/检查点",
        )
    finally:
        runtime.close()

    print("CIR 验收 Demo（Linux / 离线运行时）")
    print("=" * 64)
    for name, ok, detail in checks:
        print(f"[{'PASS' if ok else 'FAIL'}] {name}")
        if detail:
            print(f"       {detail}")
    passed = sum(1 for _, ok, _ in checks if ok)
    print("-" * 64)
    print(f"结果: {passed}/{len(checks)} 通过")
    return 0 if passed == len(checks) else 1
