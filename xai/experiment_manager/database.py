from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ExperimentDatabase:
    def __init__(self, path: str | Path):
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 30000")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS experiments (
                    experiment_id TEXT PRIMARY KEY,
                    parent_id TEXT REFERENCES experiments(experiment_id),
                    design TEXT NOT NULL,
                    source_revision TEXT,
                    configuration_json TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('planned','running','completed','failed')),
                    result_json TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS experiment_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    experiment_id TEXT NOT NULL REFERENCES experiments(experiment_id),
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS experiment_design_idx
                    ON experiments(design, created_at);
                CREATE INDEX IF NOT EXISTS experiment_event_idx
                    ON experiment_events(experiment_id, event_id);
                """
            )

    def create(
        self,
        design: str,
        configuration: dict[str, Any],
        parent_id: str | None = None,
        source_revision: str | None = None,
    ) -> str:
        experiment_id = f"EXP-{uuid.uuid4().hex}"
        now = _now()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO experiments
                    (experiment_id, parent_id, design, source_revision,
                     configuration_json, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 'planned', ?, ?)
                """,
                (
                    experiment_id,
                    parent_id,
                    design,
                    source_revision,
                    json.dumps(configuration, sort_keys=True),
                    now,
                    now,
                ),
            )
            self._event(connection, experiment_id, "planned", configuration)
        return experiment_id

    @staticmethod
    def _event(
        connection: sqlite3.Connection,
        experiment_id: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> None:
        connection.execute(
            "INSERT INTO experiment_events (experiment_id, event_type, payload_json, created_at) "
            "VALUES (?, ?, ?, ?)",
            (experiment_id, event_type, json.dumps(payload, sort_keys=True), _now()),
        )

    def start(self, experiment_id: str) -> None:
        with self._connect() as connection:
            cursor = connection.execute(
                "UPDATE experiments SET status='running', updated_at=? "
                "WHERE experiment_id=? AND status='planned'",
                (_now(), experiment_id),
            )
            if cursor.rowcount != 1:
                raise ValueError(f"Experiment is not in planned state: {experiment_id}")
            self._event(connection, experiment_id, "started", {})

    def record_event(
        self, experiment_id: str, event_type: str, payload: dict[str, Any]
    ) -> None:
        if not event_type.strip():
            raise ValueError("event_type must be non-empty")
        with self._connect() as connection:
            if not connection.execute(
                "SELECT 1 FROM experiments WHERE experiment_id=?", (experiment_id,)
            ).fetchone():
                raise ValueError(f"Unknown experiment: {experiment_id}")
            self._event(connection, experiment_id, event_type, payload)

    def finish(
        self,
        experiment_id: str,
        result: dict[str, Any],
        status: str = "completed",
    ) -> None:
        if status not in {"completed", "failed"}:
            raise ValueError("terminal experiment status must be completed or failed")
        serialized = json.dumps(result, sort_keys=True)
        with self._connect() as connection:
            cursor = connection.execute(
                "UPDATE experiments SET status=?, result_json=?, updated_at=? "
                "WHERE experiment_id=? AND status='running' AND result_json IS NULL",
                (status, serialized, _now(), experiment_id),
            )
            if cursor.rowcount != 1:
                raise ValueError(f"Experiment result is immutable or experiment is not running: {experiment_id}")
            self._event(connection, experiment_id, status, result)

    def get(self, experiment_id: str) -> dict | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM experiments WHERE experiment_id=?", (experiment_id,)
            ).fetchone()
            return self._decode_row(row) if row else None

    def list(self, design: str | None = None, limit: int = 100) -> list[dict]:
        if limit < 1:
            raise ValueError("limit must be positive")
        with self._connect() as connection:
            if design is None:
                rows = connection.execute(
                    "SELECT * FROM experiments ORDER BY created_at DESC LIMIT ?", (limit,)
                )
            else:
                rows = connection.execute(
                    "SELECT * FROM experiments WHERE design=? ORDER BY created_at DESC LIMIT ?",
                    (design, limit),
                )
            return [self._decode_row(row) for row in rows]

    def events(self, experiment_id: str) -> list[dict]:
        with self._connect() as connection:
            if not connection.execute(
                "SELECT 1 FROM experiments WHERE experiment_id=?", (experiment_id,)
            ).fetchone():
                raise ValueError(f"Unknown experiment: {experiment_id}")
            rows = connection.execute(
                "SELECT event_id, event_type, payload_json, created_at "
                "FROM experiment_events WHERE experiment_id=? ORDER BY event_id",
                (experiment_id,),
            )
            return [
                {
                    "event_id": row["event_id"],
                    "event_type": row["event_type"],
                    "payload": json.loads(row["payload_json"]),
                    "created_at": row["created_at"],
                }
                for row in rows
            ]

    @staticmethod
    def _decode_row(row: sqlite3.Row) -> dict:
        return {
            "experiment_id": row["experiment_id"],
            "parent_id": row["parent_id"],
            "design": row["design"],
            "source_revision": row["source_revision"],
            "configuration": json.loads(row["configuration_json"]),
            "status": row["status"],
            "result": json.loads(row["result_json"]) if row["result_json"] else None,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
