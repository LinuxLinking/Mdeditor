"""Neo4j query layer for production deployments.

The offline runtime uses ``InMemoryGraph``; this client executes the same
Cypher templates in ``cir/graph/queries.py`` against Neo4j for conflict
diagnosis, experience writes and version supersede. Instantiate it explicitly
so the ``neo4j`` driver stays an optional dependency.
"""

from __future__ import annotations

import json
from typing import Any

from cir.graph import queries


class Neo4jQueryLayer:
    def __init__(self, uri: str, user: str, password: str) -> None:
        try:
            from neo4j import GraphDatabase
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise RuntimeError("Neo4jQueryLayer requires the 'neo4j' package (pip install neo4j)") from exc
        self._driver = GraphDatabase.driver(uri, auth=(user, password))

    def close(self) -> None:
        self._driver.close()

    def find_resolutions(self, env_key: str, fingerprint: str) -> list[dict[str, Any]]:
        with self._driver.session() as session:
            result = session.run(
                queries.RESOLUTIONS_FOR_CONFLICT,
                env_key=env_key,
                fingerprint=fingerprint,
            )
            return [record.data() for record in result]

    def record_resolution(
        self,
        fingerprint: str,
        procedure: str,
        resolution_id: str,
        edge_id: str,
        confidence: float,
        success_rate: float,
        observed: int,
        updated_at: str,
    ) -> dict[str, Any]:
        with self._driver.session() as session:
            record = session.run(
                queries.CONSOLIDATE_RESOLUTION,
                fingerprint=fingerprint,
                procedure=procedure,
                resolution_id=resolution_id,
                edge_id=edge_id,
                confidence=confidence,
                success_rate=success_rate,
                observed=observed,
                updated_at=updated_at,
            ).single()
            return dict(record) if record else {}

    def link_episode(
        self,
        resolution_id: str,
        episode_id: str,
        task_id: str,
        agent_type: str,
        l0_pointer: dict[str, Any],
        outcome: str,
        created_at: str,
    ) -> None:
        with self._driver.session() as session:
            session.run(
                queries.LINK_EPISODE,
                resolution_id=resolution_id,
                episode_id=episode_id,
                task_id=task_id,
                agent_type=agent_type,
                l0_pointer=json.dumps(l0_pointer, ensure_ascii=False),
                outcome=outcome,
                created_at=created_at,
            )

    def supersede(self, old_edge_id: str, new_edge_id: str, reason: str, created_at: str) -> None:
        with self._driver.session() as session:
            session.run(
                queries.SUPERSEDE_RESOLUTION,
                old_edge_id=old_edge_id,
                new_edge_id=new_edge_id,
                reason=reason,
                created_at=created_at,
            )

    def fetch_episode_pointer(self, episode_id: str) -> dict[str, Any] | None:
        with self._driver.session() as session:
            record = session.run(queries.FETCH_EPISODE_POINTER, episode_id=episode_id).single()
            if record is None:
                return None
            payload = record.data().get("l0_pointer")
            return json.loads(payload) if isinstance(payload, str) else payload
