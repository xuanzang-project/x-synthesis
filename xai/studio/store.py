from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class StudioStore:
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
                CREATE TABLE IF NOT EXISTS studio_projects (
                    project_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    project_directory TEXT NOT NULL,
                    top_module TEXT NOT NULL,
                    configuration_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS studio_pdks (
                    pdk_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    root TEXT NOT NULL,
                    inventory_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS studio_plans (
                    plan_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL REFERENCES studio_projects(project_id),
                    plan_json TEXT NOT NULL,
                    approved INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS studio_jobs (
                    job_id TEXT PRIMARY KEY,
                    plan_id TEXT NOT NULL REFERENCES studio_plans(plan_id),
                    project_id TEXT NOT NULL REFERENCES studio_projects(project_id),
                    status TEXT NOT NULL CHECK(status IN (
                        'queued','running','completed','failed','cancelled'
                    )),
                    stage TEXT NOT NULL,
                    log_path TEXT NOT NULL,
                    result_path TEXT NOT NULL,
                    error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS studio_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    entity_type TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS studio_projects_updated_idx
                    ON studio_projects(updated_at);
                CREATE INDEX IF NOT EXISTS studio_jobs_status_idx
                    ON studio_jobs(status, created_at);
                CREATE INDEX IF NOT EXISTS studio_events_entity_idx
                    ON studio_events(entity_type, entity_id, event_id);
                """
            )

    @staticmethod
    def _event(
        connection: sqlite3.Connection,
        entity_type: str,
        entity_id: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> None:
        connection.execute(
            "INSERT INTO studio_events "
            "(entity_type, entity_id, event_type, payload_json, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (entity_type, entity_id, event_type, json.dumps(payload, sort_keys=True), _now()),
        )

    def create_project(self, data: dict[str, Any]) -> dict:
        project_id = f"PRJ-{uuid.uuid4().hex}"
        now = _now()
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO studio_projects "
                "(project_id,name,project_directory,top_module,configuration_json,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (
                    project_id,
                    data["name"],
                    data["project_directory"],
                    data["top_module"],
                    json.dumps(data, sort_keys=True),
                    now,
                    now,
                ),
            )
            self._event(connection, "project", project_id, "created", {"name": data["name"]})
        return self.get_project(project_id)

    def get_project(self, project_id: str) -> dict | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM studio_projects WHERE project_id=?", (project_id,)
            ).fetchone()
        return self._project(row) if row else None

    def list_projects(self, limit: int = 100) -> list[dict]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM studio_projects ORDER BY updated_at DESC LIMIT ?", (limit,)
            )
            return [self._project(row) for row in rows]

    def update_project_constraints(self, project_id: str, constraints: dict) -> dict | None:
        now = _now()
        with self._connect() as connection:
            row = connection.execute(
                "SELECT configuration_json FROM studio_projects WHERE project_id=?",
                (project_id,),
            ).fetchone()
            if row is None:
                return None
            configuration = json.loads(row["configuration_json"])
            configuration["constraints"] = constraints
            connection.execute(
                "UPDATE studio_projects SET configuration_json=?,updated_at=? WHERE project_id=?",
                (json.dumps(configuration, sort_keys=True), now, project_id),
            )
            self._event(
                connection,
                "project",
                project_id,
                "constraints_updated",
                {"constraints": constraints},
            )
        return self.get_project(project_id)

    @staticmethod
    def _project(row: sqlite3.Row) -> dict:
        return {
            "project_id": row["project_id"],
            **json.loads(row["configuration_json"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def register_pdk(self, name: str, root: str, inventory: dict) -> dict:
        pdk_id = f"PDK-{uuid.uuid4().hex}"
        now = _now()
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO studio_pdks "
                "(pdk_id,name,root,inventory_json,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?)",
                (pdk_id, name, root, json.dumps(inventory, sort_keys=True), now, now),
            )
            self._event(
                connection,
                "pdk",
                pdk_id,
                "registered",
                {"name": name, "root": root, "resource_count": inventory["resource_count"]},
            )
        return self.get_pdk_summary(pdk_id)

    def get_pdk(self, pdk_id: str) -> dict | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM studio_pdks WHERE pdk_id=?", (pdk_id,)
            ).fetchone()
        return self._pdk(row) if row else None

    def get_pdk_summary(self, pdk_id: str) -> dict | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT pdk_id,name,root,inventory_json,created_at,updated_at "
                "FROM studio_pdks WHERE pdk_id=?",
                (pdk_id,),
            ).fetchone()
        return self._pdk_summary(row) if row else None

    def list_pdks(self, limit: int = 100) -> list[dict]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT pdk_id,name,root,inventory_json,created_at,updated_at "
                "FROM studio_pdks ORDER BY updated_at DESC LIMIT ?",
                (limit,),
            )
            return [self._pdk_summary(row) for row in rows]

    def count_pdks(self) -> int:
        with self._connect() as connection:
            return connection.execute("SELECT COUNT(*) FROM studio_pdks").fetchone()[0]

    @staticmethod
    def _pdk(row: sqlite3.Row) -> dict:
        return {
            "pdk_id": row["pdk_id"],
            "name": row["name"],
            "root": row["root"],
            **json.loads(row["inventory_json"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _pdk_summary(row: sqlite3.Row) -> dict:
        inventory = json.loads(row["inventory_json"])
        return {
            "pdk_id": row["pdk_id"],
            "name": row["name"],
            "root": row["root"],
            "resource_count": inventory["resource_count"],
            "resource_counts_by_type": inventory.get("resource_counts_by_type", {}),
            "validation_status": inventory["validation_status"],
            "scan_errors": inventory.get("scan_errors", []),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def create_plan(self, project_id: str, plan: dict) -> dict:
        plan_id = f"PLAN-{uuid.uuid4().hex}"
        now = _now()
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO studio_plans "
                "(plan_id,project_id,plan_json,approved,created_at,updated_at) "
                "VALUES (?,?,?,0,?,?)",
                (plan_id, project_id, json.dumps(plan, sort_keys=True), now, now),
            )
            self._event(connection, "plan", plan_id, "proposed", {"project_id": project_id})
        return self.get_plan(plan_id)

    def get_plan(self, plan_id: str) -> dict | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM studio_plans WHERE plan_id=?", (plan_id,)
            ).fetchone()
        if not row:
            return None
        return {
            "plan_id": row["plan_id"],
            "project_id": row["project_id"],
            "plan": json.loads(row["plan_json"]),
            "approved": bool(row["approved"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def approve_plan(self, plan_id: str) -> dict | None:
        now = _now()
        with self._connect() as connection:
            cursor = connection.execute(
                "UPDATE studio_plans SET approved=1,updated_at=? "
                "WHERE plan_id=? AND approved=0",
                (now, plan_id),
            )
            if cursor.rowcount:
                self._event(connection, "plan", plan_id, "approved", {})
        return self.get_plan(plan_id)

    def create_job(
        self,
        plan_id: str,
        project_id: str,
        log_path: str,
        result_path: str,
    ) -> dict:
        job_id = f"JOB-{uuid.uuid4().hex}"
        now = _now()
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO studio_jobs "
                "(job_id,plan_id,project_id,status,stage,log_path,result_path,created_at,updated_at) "
                "VALUES (?,?,?,'queued','queued',?,?,?,?)",
                (job_id, plan_id, project_id, log_path, result_path, now, now),
            )
            self._event(connection, "job", job_id, "queued", {"plan_id": plan_id})
        return self.get_job(job_id)

    def update_job(self, job_id: str, status: str, stage: str, error: str | None = None) -> None:
        if status not in {"queued", "running", "completed", "failed", "cancelled"}:
            raise ValueError(f"Unknown job status: {status}")
        with self._connect() as connection:
            current = connection.execute(
                "SELECT status,stage FROM studio_jobs WHERE job_id=?", (job_id,)
            ).fetchone()
            if current is None:
                raise ValueError(f"Unknown job: {job_id}")
            if current["status"] in {"completed", "failed", "cancelled"}:
                return
            if current["status"] == status and current["stage"] == stage:
                return
            connection.execute(
                "UPDATE studio_jobs SET status=?,stage=?,error=?,updated_at=? WHERE job_id=?",
                (status, stage, error, _now(), job_id),
            )
            self._event(
                connection,
                "job",
                job_id,
                status,
                {"stage": stage, "error": error} if error else {"stage": stage},
            )

    def get_job(self, job_id: str) -> dict | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM studio_jobs WHERE job_id=?", (job_id,)
            ).fetchone()
        return self._job(row) if row else None

    def list_jobs(self, limit: int = 100) -> list[dict]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM studio_jobs ORDER BY created_at DESC LIMIT ?", (limit,)
            )
            return [self._job(row) for row in rows]

    @staticmethod
    def _job(row: sqlite3.Row) -> dict:
        return {
            "job_id": row["job_id"],
            "plan_id": row["plan_id"],
            "project_id": row["project_id"],
            "status": row["status"],
            "stage": row["stage"],
            "log_path": row["log_path"],
            "result_path": row["result_path"],
            "error": row["error"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def events(self, entity_type: str, entity_id: str, after: int = 0) -> list[dict]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT event_id,event_type,payload_json,created_at FROM studio_events "
                "WHERE entity_type=? AND entity_id=? AND event_id>? ORDER BY event_id",
                (entity_type, entity_id, after),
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
