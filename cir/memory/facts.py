"""Structured facts with an append-only version chain.

SQLite is the dependency-free local backend; ``MySQLFactStore`` speaks MySQL
through PyMySQL for production. Neither backend ever physically deletes a fact:
updates mark the previous row ``superseded`` and insert a new version.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class FactStore:
    placeholder = "?"
    schema_sql = """
        CREATE TABLE IF NOT EXISTS facts (
            fact_id TEXT PRIMARY KEY,
            task_id TEXT NOT NULL,
            fact_type TEXT NOT NULL,
            content TEXT NOT NULL,
            version INTEGER NOT NULL,
            parent_version_id TEXT,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else None
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = self._connect()
        self._init_schema()

    # -- backend hooks -----------------------------------------------------
    def _connect(self) -> Any:
        connection = sqlite3.connect(str(self.path))
        connection.execute("PRAGMA journal_mode=WAL")
        return connection

    def _init_schema(self) -> None:
        self._execute(self.schema_sql)
        self._conn.commit()

    # -- helpers -----------------------------------------------------------
    def _execute(self, sql: str, params: tuple[Any, ...] = ()) -> Any:
        cursor = self._conn.cursor()
        cursor.execute(sql, params)
        return cursor

    def _rows(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        cursor = self._conn.cursor()
        cursor.execute(sql, params)
        rows = cursor.fetchall()
        if not rows:
            return []
        if isinstance(rows[0], dict):
            raw_rows = [dict(row) for row in rows]
        else:
            columns = [description[0] for description in cursor.description]
            raw_rows = [dict(zip(columns, row)) for row in rows]
        for row in raw_rows:
            row["content"] = json.loads(row["content"]) if isinstance(row["content"], str) else row["content"]
        return raw_rows

    def _row(self, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
        rows = self._rows(sql, params)
        return rows[0] if rows else None

    # -- public API --------------------------------------------------------
    def add_fact(self, task_id: str, fact_type: str, content: dict[str, Any]) -> dict[str, Any]:
        active = self._row(
            f"SELECT * FROM facts WHERE task_id = {self.placeholder} AND fact_type = {self.placeholder} "
            f"AND status = 'active' ORDER BY version DESC LIMIT 1",
            (task_id, fact_type),
        )
        version = int(active["version"]) + 1 if active else 1
        parent_id = active["fact_id"] if active else None
        if active:
            self._execute(
                f"UPDATE facts SET status = 'superseded' WHERE fact_id = {self.placeholder}",
                (active["fact_id"],),
            )
        fact_id = str(uuid.uuid4())
        self._execute(
            f"INSERT INTO facts (fact_id, task_id, fact_type, content, version, parent_version_id, status, created_at) "
            f"VALUES ({self.placeholder}, {self.placeholder}, {self.placeholder}, {self.placeholder}, "
            f"{self.placeholder}, {self.placeholder}, {self.placeholder}, {self.placeholder})",
            (fact_id, task_id, fact_type, json.dumps(content, ensure_ascii=False), version, parent_id, "active", _now()),
        )
        self._conn.commit()
        fact = self.get_fact(fact_id)
        if fact is None:  # pragma: no cover - defensive
            raise RuntimeError("inserted fact could not be read back")
        return fact

    def get_fact(self, fact_id: str) -> dict[str, Any] | None:
        return self._row(f"SELECT * FROM facts WHERE fact_id = {self.placeholder}", (fact_id,))

    def active_facts(self, task_id: str | None = None) -> list[dict[str, Any]]:
        if task_id is None:
            return self._rows("SELECT * FROM facts WHERE status = 'active' ORDER BY created_at")
        return self._rows(
            f"SELECT * FROM facts WHERE task_id = {self.placeholder} AND status = 'active' ORDER BY created_at",
            (task_id,),
        )

    def history(self, task_id: str, fact_type: str | None = None) -> list[dict[str, Any]]:
        if fact_type is None:
            return self._rows(
                f"SELECT * FROM facts WHERE task_id = {self.placeholder} ORDER BY version",
                (task_id,),
            )
        return self._rows(
            f"SELECT * FROM facts WHERE task_id = {self.placeholder} AND fact_type = {self.placeholder} ORDER BY version",
            (task_id, fact_type),
        )

    def close(self) -> None:
        self._conn.close()


class MySQLFactStore(FactStore):
    """Production MySQL backend (optional PyMySQL dependency)."""

    placeholder = "%s"
    schema_sql = """
        CREATE TABLE IF NOT EXISTS facts (
            fact_id VARCHAR(36) PRIMARY KEY,
            task_id VARCHAR(128) NOT NULL,
            fact_type VARCHAR(32) NOT NULL,
            content TEXT NOT NULL,
            version INT NOT NULL,
            parent_version_id VARCHAR(36),
            status VARCHAR(16) NOT NULL,
            created_at VARCHAR(40) NOT NULL,
            KEY idx_facts_task_status (task_id, fact_type, status)
        ) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4
    """

    def __init__(
        self,
        host: str = "127.0.0.1",
        user: str = "cir",
        password: str = "",
        database: str = "cir",
        port: int = 3306,
    ) -> None:
        try:
            import pymysql
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise RuntimeError("MySQLFactStore requires PyMySQL (pip install PyMySQL)") from exc
        self.path = None
        self._conn = pymysql.connect(
            host=host,
            user=user,
            password=password,
            database=database,
            port=port,
            autocommit=False,
            cursorclass=pymysql.cursors.DictCursor,
        )
        self._init_schema()
