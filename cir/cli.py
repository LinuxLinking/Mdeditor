"""CIR command line interface."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import yaml

from cir.errors import CIRException, IntentValidationError
from cir.graph.store import InMemoryGraph
from cir.intent.classifier import classify
from cir.intent.loader import load_intent
from cir.routing.agent_registry import AgentRegistry
from cir.runtime.compiler import compile_intent
from cir.runtime.orchestrator import CodingIntentRuntime
from cir.scenarios.demo import run_demo


def _project_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def _load_fixture(path: str | None) -> dict[str, Any] | None:
    if path is None:
        return None
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def _cmd_validate(args: argparse.Namespace) -> int:
    intent = load_intent(args.intent)
    print(f"OK {intent.intent_id}: {len(intent.constraints)} constraint(s), {len(intent.probes.commands)} probe(s)")
    return 0


def _cmd_compile(args: argparse.Namespace) -> int:
    intent = load_intent(args.intent)
    classification = classify(intent)
    registry = AgentRegistry(_project_root() / "agents")
    compiled = compile_intent(intent, classification.scenario, registry)
    _print_json({"classification": classification.to_dict(), "compiled": compiled.to_dict()})
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    intent = load_intent(args.intent)
    runtime = CodingIntentRuntime(
        state_dir=args.state_dir,
        project_root=_project_root(),
        reset=args.reset,
        executor_simulated=not args.real_execution,
    )
    try:
        result = runtime.run(intent, args.session, _load_fixture(args.fixture))
    finally:
        runtime.close()
    if args.json:
        _print_json(result.to_dict())
    else:
        print(f"intent     : {result.intent_id} / {result.session_id}")
        print(f"scenario   : {result.scenario}")
        print(f"conflicts  : {len(result.conflicts)}")
        for conflict in result.conflicts:
            print(f"  - {conflict['kind']}: {conflict['message']}")
        if result.diagnosis:
            print("candidates :")
            for candidate in result.diagnosis["candidates"]:
                print(
                    f"  - {candidate['procedure']} confidence={candidate['confidence']} "
                    f"observed={candidate['observed']} source={candidate['source']}"
                )
        if result.selected_resolution:
            print(f"selected   : {result.selected_resolution['procedure']}")
        if result.verification:
            print(f"verification: {result.verification['command']} exit={result.verification['exit_code']} passed={result.verification['passed']}")
        print(f"consolidated: {len(result.consolidated)} record(s)")
        print(f"residue    : {result.residue or 'none'}")
        print(f"effects    : {result.effects_active} active")
    return 3 if result.unresolved else 0


def _cmd_demo(args: argparse.Namespace) -> int:
    return run_demo(state_dir=args.state_dir, reset=not args.keep_state, project_root=_project_root())


def _cmd_graph(args: argparse.Namespace) -> int:
    path = Path(args.state_dir) / "graph.json"
    if not path.exists():
        print(f"graph not found: {path}")
        return 2
    graph = InMemoryGraph.load(path)
    payload = {
        "stats": graph.stats(),
        "resolutions": {
            "node>=18": graph.find_resolutions("node", "14", "node>=18"),
            "python>=3.10": graph.find_resolutions("python", "3.9", "python>=3.10"),
        },
    }
    _print_json(payload)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cir", description="Coding Intent Runtime")
    subparsers = parser.add_subparsers(dest="command", required=True)

    validate = subparsers.add_parser("validate", help="validate an intent DSL file")
    validate.add_argument("--intent", required=True)
    validate.set_defaults(func=_cmd_validate)

    compile_cmd = subparsers.add_parser("compile", help="compile an intent into agent/plugin configuration")
    compile_cmd.add_argument("--intent", required=True)
    compile_cmd.set_defaults(func=_cmd_compile)

    run = subparsers.add_parser("run", help="execute a coding intent")
    run.add_argument("--intent", required=True)
    run.add_argument("--fixture", default=None, help="fixture YAML for deterministic environment probes")
    run.add_argument("--session", default=None)
    run.add_argument("--state-dir", default=".cir/state")
    run.add_argument("--reset", action="store_true", help="clear state before running")
    run.add_argument("--json", action="store_true")
    run.add_argument("--real-execution", action="store_true", help="disable simulated resolution execution")
    run.set_defaults(func=_cmd_run)

    demo = subparsers.add_parser("demo", help="run the end-to-end acceptance demo")
    demo.add_argument("--state-dir", default=".cir/state")
    demo.add_argument("--keep-state", action="store_true")
    demo.set_defaults(func=_cmd_demo)

    graph = subparsers.add_parser("graph", help="inspect the experience graph")
    graph.add_argument("--state-dir", default=".cir/state")
    graph.set_defaults(func=_cmd_graph)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except IntentValidationError as exc:
        print(f"intent validation failed: {exc}")
        return 2
    except CIRException as exc:
        print(f"cir error: {exc}")
        return 1
    except FileNotFoundError as exc:
        print(f"file not found: {exc}")
        return 2
