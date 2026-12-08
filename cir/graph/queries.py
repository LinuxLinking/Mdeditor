"""Cypher templates used by the Neo4j adapter and documented for operators."""

RESOLUTIONS_FOR_CONFLICT = """
MATCH (e:EnvState {name: $env_key})
      -[:CONFLICTS_WITH]->
      (r:Requirement {fingerprint: $fingerprint})
      -[rel:RESOLVED_BY]->
      (res:Resolution)
WHERE coalesce(rel.status, 'active') <> 'superseded'
RETURN rel.id              AS edge_id,
       res.id              AS resolution_id,
       coalesce(rel.procedure, res.procedure) AS procedure,
       rel.confidence      AS confidence,
       rel.success_rate    AS success_rate,
       rel.observed        AS observed,
       rel.source          AS source
ORDER BY confidence DESC, observed DESC
"""

EPISODES_FOR_RESOLUTION = """
MATCH (ep:Episode)-[:LEARNED_PATTERN]->(res:Resolution {id: $resolution_id})
RETURN ep.id AS episode_id, ep.l0_pointer AS l0_pointer, ep.task_id AS task_id
"""

CONSOLIDATE_RESOLUTION = """
MERGE (r:Requirement {fingerprint: $fingerprint})
MERGE (res:Resolution {id: $resolution_id})
  SET res.procedure = $procedure
MERGE (r)-[rel:RESOLVED_BY {id: $edge_id}]->(res)
  SET rel.confidence = $confidence,
      rel.success_rate = $success_rate,
      rel.observed = $observed,
      rel.procedure = $procedure,
      rel.source = 'consolidated',
      rel.status = 'active',
      rel.updated_at = $updated_at
RETURN rel.id AS edge_id
"""

LINK_EPISODE = """
MATCH (res:Resolution {id: $resolution_id})
MERGE (ep:Episode {id: $episode_id})
  SET ep.task_id = $task_id,
      ep.agent_type = $agent_type,
      ep.l0_pointer = $l0_pointer,
      ep.outcome = $outcome,
      ep.created_at = $created_at
MERGE (ep)-[:LEARNED_PATTERN]->(res)
"""

SUPERSEDE_RESOLUTION = """
MATCH (old:Resolution)-[old_rel:RESOLVED_BY]->()
WHERE old_rel.id = $old_edge_id
MATCH (new:Resolution)-[new_rel:RESOLVED_BY]->()
WHERE new_rel.id = $new_edge_id
SET old_rel.status = 'superseded', old_rel.superseded_by = $new_edge_id
MERGE (old)-[:SUPERSEDED_BY {reason: $reason, created_at: $created_at}]->(new)
"""

FETCH_EPISODE_POINTER = """
MATCH (ep:Episode {id: $episode_id})
RETURN ep.l0_pointer AS l0_pointer
"""
