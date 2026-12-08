"""Seed experience pack.

Cold start would otherwise degrade version diagnosis to free-form guessing.
These entries encode common runtime compatibility knowledge, including a
negative experience that is kept rather than deleted.
"""

from __future__ import annotations

from datetime import datetime, timezone

from cir.graph.store import InMemoryGraph


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def seed_graph() -> InMemoryGraph:
    graph = InMemoryGraph()

    for agent in ("EnvDoctor", "CodeWriter", "TestRunner"):
        graph.add_node("AgentType", {"name": agent}, f"agent:{agent}")

    # node 14 vs >= 18
    graph.add_node(
        "EnvState",
        {"name": "node", "version": "14", "raw_version": "v14.21.3"},
        "env:node:14",
    )
    graph.add_node(
        "Requirement",
        {"name": "node", "range": ">=18", "fingerprint": "node>=18"},
        "req:node:>=18",
    )
    graph.add_edge(
        "env:node:14",
        "CONFLICTS_WITH",
        "req:node:>=18",
        {"detected_at": _now(), "source": "seed"},
        "rel:conflict:node14",
    )
    graph.add_node(
        "Resolution",
        {"procedure": "nvm install 18 && nvm use 18"},
        "res:nvm18",
    )
    graph.add_edge(
        "req:node:>=18",
        "RESOLVED_BY",
        "res:nvm18",
        {
            "confidence": 0.92,
            "success_rate": 0.93,
            "observed": 15,
            "procedure": "nvm install 18 && nvm use 18",
            "source": "seed",
            "status": "active",
        },
        "rel:res:nvm18",
    )
    graph.add_node(
        "Resolution",
        {"procedure": "apt-get install nodejs"},
        "res:apt-nodejs",
    )
    graph.add_edge(
        "req:node:>=18",
        "RESOLVED_BY",
        "res:apt-nodejs",
        {
            "confidence": 0.31,
            "success_rate": 0.35,
            "observed": 12,
            "procedure": "apt-get install nodejs",
            "source": "seed",
            "status": "active",
            "note": "negative experience retained; distribution package lags behind",
        },
        "rel:res:apt-nodejs",
    )

    # python 3.9 vs >= 3.10
    graph.add_node(
        "EnvState",
        {"name": "python", "version": "3.9", "raw_version": "3.9.18"},
        "env:python:3.9",
    )
    graph.add_node(
        "Requirement",
        {"name": "python", "range": ">=3.10", "fingerprint": "python>=3.10"},
        "req:python:>=3.10",
    )
    graph.add_edge(
        "env:python:3.9",
        "CONFLICTS_WITH",
        "req:python:>=3.10",
        {"detected_at": _now(), "source": "seed"},
        "rel:conflict:python39",
    )
    graph.add_node(
        "Resolution",
        {"procedure": "pyenv install 3.12.3 && pyenv global 3.12.3"},
        "res:pyenv312",
    )
    graph.add_edge(
        "req:python:>=3.10",
        "RESOLVED_BY",
        "res:pyenv312",
        {
            "confidence": 0.9,
            "success_rate": 0.91,
            "observed": 11,
            "procedure": "pyenv install 3.12.3 && pyenv global 3.12.3",
            "source": "seed",
            "status": "active",
        },
        "rel:res:pyenv312",
    )
    graph.add_node(
        "Resolution",
        {"procedure": "apt-get install python3.10"},
        "res:apt-python310",
    )
    graph.add_edge(
        "req:python:>=3.10",
        "RESOLVED_BY",
        "res:apt-python310",
        {
            "confidence": 0.42,
            "success_rate": 0.48,
            "observed": 6,
            "procedure": "apt-get install python3.10",
            "source": "seed",
            "status": "active",
            "note": "negative experience retained; system python may shadow it",
        },
        "rel:res:apt-python310",
    )

    return graph
