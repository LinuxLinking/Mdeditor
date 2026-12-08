-- CIR experience graph schema (Neo4j 5.x).
-- Node labels: AgentType, Episode, EnvState, Requirement, ConflictSignal,
--              Resolution, CodeArtifact
-- Relationship types: LEARNED_PATTERN, MENTIONS, CAUSES, CONFLICTS_WITH,
--                      RESOLVED_BY, SUPERSEDED_BY

CREATE CONSTRAINT agent_type_name IF NOT EXISTS
FOR (n:AgentType) REQUIRE n.name IS UNIQUE;

CREATE CONSTRAINT env_state_key IF NOT EXISTS
FOR (n:EnvState) REQUIRE (n.name, n.version) IS UNIQUE;

CREATE CONSTRAINT requirement_fingerprint IF NOT EXISTS
FOR (n:Requirement) REQUIRE n.fingerprint IS UNIQUE;

CREATE CONSTRAINT resolution_id IF NOT EXISTS
FOR (n:Resolution) REQUIRE n.id IS UNIQUE;

CREATE CONSTRAINT episode_id IF NOT EXISTS
FOR (n:Episode) REQUIRE n.id IS UNIQUE;

CREATE INDEX resolution_procedure IF NOT EXISTS
FOR (n:Resolution) ON (n.procedure);

CREATE INDEX episode_task IF NOT EXISTS
FOR (n:Episode) ON (n.task_id);

// Resolution edges carry: confidence, success_rate, observed, procedure,
// source, status, created_at, updated_at, superseded_by
// Episode nodes carry: task_id, agent_type, l0_pointer (JSON string), outcome,
// verified, created_at
