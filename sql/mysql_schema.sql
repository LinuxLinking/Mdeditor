-- CIR structured facts store (MySQL 8.x reference DDL).
-- Semantics: append-only version chain, never physical delete.
CREATE TABLE IF NOT EXISTS facts (
  fact_id          CHAR(36)     NOT NULL,
  task_id          VARCHAR(128) NOT NULL,
  fact_type        ENUM('constraint', 'env_baseline', 'user_pref') NOT NULL,
  content          JSON         NOT NULL,
  version          INT          NOT NULL,
  parent_version_id CHAR(36)    NULL,
  status           ENUM('active', 'superseded', 'deprecated') NOT NULL DEFAULT 'active',
  created_at       DATETIME(3)  NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  PRIMARY KEY (fact_id),
  KEY idx_facts_task_type_status (task_id, fact_type, status),
  KEY idx_facts_parent (parent_version_id),
  CONSTRAINT fk_facts_parent FOREIGN KEY (parent_version_id) REFERENCES facts (fact_id)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4;

-- Query rule: only read active versions; history is reached through parent_version_id.
-- SELECT * FROM facts WHERE task_id = ? AND status = 'active';
