"""In-memory property graph with a Neo4j-compatible query contract.

The demo and tests use this store; ``Neo4jQueryLayer`` in ``neo4j_store.py``
runs the same Cypher templates against a real Neo4j instance.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cir.versioning import split_fingerprint


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class GraphNode:
    id: str
    type: str
    props: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "type": self.type, "props": dict(self.props)}


@dataclass
class GraphEdge:
    id: str
    src: str
    type: str
    dst: str
    props: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "src": self.src, "type": self.type, "dst": self.dst, "props": dict(self.props)}


class InMemoryGraph:
    """Small property graph covering the queries CIR needs."""

    def __init__(self) -> None:
        self.nodes: dict[str, GraphNode] = {}
        self.edges: list[GraphEdge] = []

    # -- primitives --------------------------------------------------------
    def add_node(self, node_type: str, props: dict[str, Any], node_id: str | None = None) -> str:
        identifier = node_id or f"{node_type.lower()}:{uuid.uuid4().hex[:12]}"
        existing = self.nodes.get(identifier)
        if existing is None:
            self.nodes[identifier] = GraphNode(id=identifier, type=node_type, props=dict(props))
        else:
            existing.props.update(props)
        return identifier

    def add_edge(
        self,
        src: str,
        edge_type: str,
        dst: str,
        props: dict[str, Any] | None = None,
        edge_id: str | None = None,
    ) -> str:
        if src not in self.nodes or dst not in self.nodes:
            raise KeyError(f"edge endpoints must exist: {src} -> {dst}")
        identifier = edge_id or f"rel:{uuid.uuid4().hex[:12]}"
        self.edges.append(GraphEdge(id=identifier, src=src, type=edge_type, dst=dst, props=dict(props or {})))
        return identifier

    def get_node(self, node_id: str) -> GraphNode | None:
        return self.nodes.get(node_id)

    def get_edge(self, edge_id: str) -> GraphEdge | None:
        for edge in self.edges:
            if edge.id == edge_id:
                return edge
        return None

    def nodes_of(self, node_type: str) -> list[GraphNode]:
        return [node for node in self.nodes.values() if node.type == node_type]

    def edges_of(self, edge_type: str) -> list[GraphEdge]:
        return [edge for edge in self.edges if edge.type == edge_type]

    def outgoing(self, node_id: str, edge_type: str | None = None) -> list[GraphEdge]:
        return [
            edge
            for edge in self.edges
            if edge.src == node_id and (edge_type is None or edge.type == edge_type)
        ]

    def incoming(self, node_id: str, edge_type: str | None = None) -> list[GraphEdge]:
        return [
            edge
            for edge in self.edges
            if edge.dst == node_id and (edge_type is None or edge.type == edge_type)
        ]

    # -- domain queries ----------------------------------------------------
    def find_requirement_node(self, fingerprint: str) -> GraphNode | None:
        for node in self.nodes_of("Requirement"):
            if node.props.get("fingerprint") == fingerprint:
                return node
        return None

    def ensure_requirement(self, fingerprint: str) -> str:
        existing = self.find_requirement_node(fingerprint)
        if existing is not None:
            return existing.id
        key, op, value = split_fingerprint(fingerprint)
        return self.add_node(
            "Requirement",
            {"name": key, "range": f"{op}{value}", "fingerprint": fingerprint},
            f"req:{key}:{op}{value}",
        )

    def find_resolutions(self, env_key: str, env_version: str | None, fingerprint: str) -> list[dict[str, Any]]:
        requirement = self.find_requirement_node(fingerprint)
        if requirement is None:
            return []
        candidates: dict[str, dict[str, Any]] = {}
        for edge in self.outgoing(requirement.id, "RESOLVED_BY"):
            if edge.props.get("status") == "superseded":
                continue
            resolution = self.get_node(edge.dst)
            if resolution is None:
                continue
            procedure = edge.props.get("procedure") or resolution.props.get("procedure", "")
            success_rate = float(edge.props.get("success_rate", 0.0))
            confidence = float(edge.props.get("confidence", 0.0))
            observed = int(edge.props.get("observed", 0))
            episodes = [e.src for e in self.incoming(resolution.id, "LEARNED_PATTERN")]
            candidate = {
                "edge_id": edge.id,
                "resolution_id": resolution.id,
                "procedure": procedure,
                "confidence": confidence,
                "success_rate": success_rate,
                "observed": observed,
                "source": edge.props.get("source", "unknown"),
                "negative": success_rate < 0.5,
                "episodes": episodes,
            }
            score = confidence * 0.5 + success_rate * 0.3 + min(observed, 20) / 20.0 * 0.2
            candidate["score"] = round(score, 4)
            previous = candidates.get(procedure)
            if previous is None or (
                candidate["confidence"],
                candidate["success_rate"],
                candidate["observed"],
            ) > (
                previous["confidence"],
                previous["success_rate"],
                previous["observed"],
            ):
                candidates[procedure] = candidate
        ordered = sorted(
            candidates.values(),
            key=lambda item: (
                not item["negative"],
                item["confidence"],
                item["success_rate"],
                item["observed"],
            ),
            reverse=True,
        )
        return ordered

    def supersede(self, old_edge_id: str, new_edge_id: str, reason: str = "") -> None:
        old_edge = self.get_edge(old_edge_id)
        new_edge = self.get_edge(new_edge_id)
        if old_edge is None or new_edge is None:
            raise KeyError("cannot supersede an unknown edge")
        old_edge.props["status"] = "superseded"
        old_edge.props["superseded_by"] = new_edge_id
        self.add_edge(
            old_edge.dst,
            "SUPERSEDED_BY",
            new_edge.dst,
            {"reason": reason, "created_at": _now()},
        )

    # -- persistence -------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return {
            "nodes": [node.to_dict() for node in self.nodes.values()],
            "edges": [edge.to_dict() for edge in self.edges],
        }

    def stats(self) -> dict[str, Any]:
        node_counts: dict[str, int] = {}
        edge_counts: dict[str, int] = {}
        for node in self.nodes.values():
            node_counts[node.type] = node_counts.get(node.type, 0) + 1
        for edge in self.edges:
            edge_counts[edge.type] = edge_counts.get(edge.type, 0) + 1
        return {"nodes": node_counts, "edges": edge_counts}

    def save(self, path: str | Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "InMemoryGraph":
        graph = cls()
        for node in payload.get("nodes", []):
            graph.add_node(node["type"], node.get("props", {}), node["id"])
        for edge in payload.get("edges", []):
            graph.add_edge(edge["src"], edge["type"], edge["dst"], edge.get("props", {}), edge["id"])
        return graph

    @classmethod
    def load(cls, path: str | Path) -> "InMemoryGraph":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))
