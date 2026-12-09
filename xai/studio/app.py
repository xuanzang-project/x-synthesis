from __future__ import annotations

import asyncio
import glob
import json
import os
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from orchestration.flow_manager import tool_config
from xai.experiment_manager import ExperimentDatabase

from .architecture import analyze_rtl
from .constraints import validate_constraints
from .jobs import JobManager, read_job_report
from .models import (
    AnalyzeReportRequest,
    ArchitectureRequest,
    ConstraintSpec,
    PDKScanRequest,
    PlanRequest,
    ProjectConstraintsUpdate,
    ProjectCreate,
)
from .pdk import scan_pdk
from .planner import build_flow_plan
from .store import StudioStore
from xai.report_analyzer import analyze_report


ROOT = Path(__file__).resolve().parents[2]
STUDIO_ROOT = Path(
    os.environ.get("XAI_STUDIO_WORKSPACE", ROOT / "build/xai/studio")
).expanduser().resolve()
DATABASE_PATH = Path(
    os.environ.get("XAI_STUDIO_DATABASE", STUDIO_ROOT / "studio.sqlite")
).expanduser().resolve()
EXPERIMENT_DATABASE = Path(
    os.environ.get("XAI_DATABASE", ROOT / "build/xai/experiments.sqlite")
).expanduser().resolve()
STATIC_ROOT = Path(__file__).resolve().parent / "static"
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "[::1]", "::1"}


def _is_beneath(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _expand_liberty_patterns(patterns: list[str], label: str) -> list[Path]:
    expanded: list[Path] = []
    for value in patterns:
        pattern = str(Path(value).expanduser())
        if glob.has_magic(pattern):
            matches = []
            for match in glob.iglob(pattern):
                matches.append(match)
                if len(matches) > 1024:
                    raise HTTPException(
                        status_code=422,
                        detail=f"{label} pattern matched more than 1024 files: {value}",
                    )
            if not matches:
                raise HTTPException(
                    status_code=422,
                    detail=f"{label} pattern matched no files: {value}",
                )
            candidates = sorted(matches)
        else:
            candidates = [pattern]
        for candidate in candidates:
            try:
                path = Path(candidate).resolve(strict=True)
            except OSError as error:
                raise HTTPException(
                    status_code=422,
                    detail=f"Selected {label.lower()} does not exist: {candidate}",
                ) from error
            if not path.is_file():
                raise HTTPException(
                    status_code=422,
                    detail=f"Selected {label.lower()} is not a file: {candidate}",
                )
            if path.suffix.lower() not in {".lib", ".liberty"}:
                raise HTTPException(
                    status_code=422,
                    detail=f"Selected {label.lower()} is not a .lib or .liberty file: {candidate}",
                )
            if path in expanded:
                raise HTTPException(
                    status_code=422,
                    detail=f"{label} paths or patterns selected the same file more than once: {path}",
                )
            expanded.append(path)
    return expanded


def _resource_metrics() -> dict:
    cpu_count = os.cpu_count()
    result: dict[str, Any] = {
        "cpu_logical_count": cpu_count,
        "cpu_utilization_percent": None,
        "memory_total_bytes": None,
        "memory_available_bytes": None,
        "source": "not_available",
    }
    meminfo = Path("/proc/meminfo")
    stat = Path("/proc/stat")
    if meminfo.is_file():
        try:
            values = {}
            for line in meminfo.read_text(encoding="ascii").splitlines():
                key, raw = line.split(":", maxsplit=1)
                parts = raw.split()
                if parts and parts[0].isdigit():
                    values[key] = int(parts[0]) * (1024 if len(parts) > 1 and parts[1] == "kB" else 1)
            result["memory_total_bytes"] = values.get("MemTotal")
            result["memory_available_bytes"] = values.get("MemAvailable")
            result["source"] = "/proc"
        except (OSError, ValueError):
            pass
    if stat.is_file():
        try:
            def cpu_counters() -> tuple[int, int]:
                fields = stat.read_text(encoding="ascii").splitlines()[0].split()[1:]
                counters = [int(value) for value in fields]
                idle = counters[3] + (counters[4] if len(counters) > 4 else 0)
                return sum(counters), idle

            first_total, first_idle = cpu_counters()
            time.sleep(0.05)
            second_total, second_idle = cpu_counters()
            delta_total = second_total - first_total
            delta_idle = second_idle - first_idle
            if delta_total > 0:
                result["cpu_utilization_percent"] = round(
                    100 * (delta_total - delta_idle) / delta_total, 1
                )
                result["source"] = "/proc"
        except (OSError, ValueError, IndexError):
            pass
    return result


def create_app(
    database_path: str | Path = DATABASE_PATH,
    workspace_root: str | Path = STUDIO_ROOT,
    experiment_database: str | Path = EXPERIMENT_DATABASE,
    enforce_loopback: bool = True,
) -> FastAPI:
    database_file = Path(database_path).expanduser().resolve()
    workspace = Path(workspace_root).expanduser().resolve()
    experiment_db_path = Path(experiment_database).expanduser().resolve()
    store = StudioStore(database_file)
    jobs = JobManager(store, workspace, experiment_db_path)

    @asynccontextmanager
    async def lifespan(_application: FastAPI):
        yield
        jobs.close()

    application = FastAPI(
        title="XAI Studio API",
        version="1.0.0",
        description=(
            "Local engineering API for project inventory, PDK inspection, "
            "explainable flow plans, and approved XAI optimization jobs. "
            "Physical implementation is not yet available."
        ),
        lifespan=lifespan,
    )
    application.state.store = store
    application.state.jobs = jobs
    application.state.workspace_root = workspace
    application.state.experiment_database = experiment_db_path
    application.state.enforce_loopback = enforce_loopback

    @application.middleware("http")
    async def local_only(request: Request, call_next):
        if application.state.enforce_loopback:
            peer = request.client.host if request.client else ""
            raw_host = request.headers.get("host", "")
            host = raw_host.rsplit(":", maxsplit=1)[0] if raw_host.startswith("[") else raw_host.split(":", maxsplit=1)[0]
            host = host.lower()
            if peer not in {"127.0.0.1", "::1", "localhost", "testclient"}:
                return JSONResponse(
                    status_code=403,
                    content={"detail": "XAI Studio API accepts local clients only"},
                )
            if host not in LOOPBACK_HOSTS:
                return JSONResponse(
                    status_code=403,
                    content={"detail": "Use a localhost Host header"},
                )
        return await call_next(request)

    @application.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC_ROOT / "index.html")

    application.mount("/assets", StaticFiles(directory=STATIC_ROOT), name="assets")

    @application.get("/api/dashboard")
    def dashboard():
        experiment_count = 0
        recent_experiments = []
        best_area = None
        best_delay = None
        last_success = None
        if experiment_db_path.is_file():
            records = ExperimentDatabase(experiment_db_path).list(limit=10000)
            experiment_count = len(records)
            recent_experiments = records[:10]
            verified = [
                item for item in records
                if item["status"] == "completed"
                and (item.get("result") or {}).get("formal", {}).get("status") == "passed"
            ]
            measured = [
                result
                for item in verified
                for result in ((item.get("result") or {}).get("analysis") or {}).get("results", [])
                if result.get("area") is not None or result.get("delay") is not None
            ]
            areas = [item["area"] for item in measured if item.get("area") is not None]
            delays = [item["delay"] for item in measured if item.get("delay") is not None]
            best_area = min(areas) if areas else None
            best_delay = min(delays) if delays else None
            last_success = verified[0] if verified else None
        projects = store.list_projects(limit=10)
        current_jobs = store.list_jobs(limit=10000)
        return {
            "project_count": len(store.list_projects(limit=10000)),
            "active_job_count": sum(job["status"] in {"queued", "running"} for job in current_jobs),
            "experiment_count": experiment_count,
            "best_measured_area": best_area,
            "best_measured_delay_s": best_delay,
            "latest_verified_experiment": last_success,
            "formal_status": (
                "passed" if last_success else "not_run"
            ),
            "pdk_count": store.count_pdks(),
            "projects": projects,
            "recent_jobs": current_jobs[:8],
            "recent_experiments": recent_experiments,
            "tools": tool_config.discover(),
            "resources": _resource_metrics(),
            "deepseek_configured": bool(os.environ.get("DEEPSEEK_API_KEY")),
            "capabilities": {
                "physical_design": "unavailable",
                "timing_scope": "pre-layout",
                "formal_scope": "combinational RTL-to-mapped-netlist equivalence",
            },
        }

    @application.get("/api/projects")
    def list_projects(limit: int = Query(default=100, ge=1, le=1000)):
        return store.list_projects(limit)

    @application.post("/api/projects", status_code=201)
    def create_project(payload: ProjectCreate):
        project_dir = Path(payload.project_directory).expanduser().resolve()
        if not project_dir.is_dir():
            raise HTTPException(status_code=422, detail="project_directory must be an existing directory")
        sources = []
        for value in payload.rtl_files:
            expanded = Path(value).expanduser()
            pattern = (
                str(expanded)
                if expanded.is_absolute()
                else f"{glob.escape(str(project_dir))}/{expanded.as_posix()}"
            )
            if glob.has_magic(pattern):
                matches = []
                for match in glob.iglob(pattern, recursive=True):
                    matches.append(match)
                    if len(sources) + len(matches) > 100:
                        raise HTTPException(
                            status_code=422,
                            detail="RTL source patterns may match at most 100 files.",
                        )
                if not matches:
                    raise HTTPException(
                        status_code=422,
                        detail=f"RTL source pattern matched no files: {value}",
                    )
                candidates = sorted(matches)
            else:
                candidates = [pattern]
            for candidate in candidates:
                try:
                    source = Path(candidate).resolve(strict=True)
                except OSError as error:
                    raise HTTPException(
                        status_code=422,
                        detail=f"RTL file does not exist: {candidate}",
                    ) from error
                if not source.is_file() or not _is_beneath(source, project_dir):
                    raise HTTPException(
                        status_code=422,
                        detail=f"RTL files must exist under project_directory: {candidate}",
                    )
                if source.suffix.lower() not in {".v", ".sv"}:
                    raise HTTPException(status_code=422, detail=f"Unsupported RTL source type: {source.suffix}")
                sources.append(str(source))
        if not sources:
            raise HTTPException(status_code=422, detail="At least one RTL source file is required")
        if len(set(sources)) != len(sources):
            raise HTTPException(
                status_code=422,
                detail="RTL source files must be unique; overlapping paths or patterns selected a file more than once.",
            )
        pdk_id = payload.pdk_id
        if pdk_id and not store.get_pdk(pdk_id):
            raise HTTPException(status_code=404, detail=f"Unknown PDK: {pdk_id}")
        data = payload.model_dump()
        data["project_directory"] = str(project_dir)
        data["rtl_files"] = sources
        return store.create_project(data)

    @application.get("/api/projects/{project_id}")
    def get_project(project_id: str):
        project = store.get_project(project_id)
        if not project:
            raise HTTPException(status_code=404, detail="Project not found")
        return project

    @application.put("/api/projects/{project_id}/constraints")
    def update_project_constraints(project_id: str, payload: ProjectConstraintsUpdate):
        project = store.update_project_constraints(
            project_id, payload.constraints.model_dump()
        )
        if not project:
            raise HTTPException(status_code=404, detail="Project not found")
        return project

    @application.get("/api/pdks")
    def list_pdks(limit: int = Query(default=100, ge=1, le=1000)):
        return store.list_pdks(limit)

    @application.post("/api/pdks/scan", status_code=201)
    def scan_and_register_pdk(payload: PDKScanRequest):
        try:
            inventory = scan_pdk(payload.name, payload.root)
        except (OSError, ValueError) as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        return store.register_pdk(payload.name, inventory["root"], inventory)

    @application.get("/api/pdks/{pdk_id}")
    def get_pdk(pdk_id: str):
        pdk = store.get_pdk(pdk_id)
        if not pdk:
            raise HTTPException(status_code=404, detail="PDK not found")
        return pdk

    @application.post("/api/architecture/analyze")
    def architecture_analyze(payload: ArchitectureRequest):
        project = store.get_project(payload.project_id)
        if not project:
            raise HTTPException(status_code=404, detail="Project not found")
        try:
            return analyze_rtl(
                project["rtl_files"],
                project["top_module"],
                frontend=payload.frontend,
                output_root=workspace / "analysis",
            )
        except (OSError, ValueError, RuntimeError) as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @application.post("/api/constraints/validate")
    def constraints_validate(payload: ConstraintSpec):
        return validate_constraints(payload)

    @application.post("/api/flows/plan", status_code=201)
    def create_flow_plan(payload: PlanRequest):
        project = store.get_project(payload.project_id)
        if not project:
            raise HTTPException(status_code=404, detail="Project not found")
        pdk = store.get_pdk(project["pdk_id"]) if project.get("pdk_id") else None
        if project.get("pdk_id") and pdk is None:
            raise HTTPException(status_code=409, detail="Project references an unregistered PDK")
        if payload.enable_deepseek and not os.environ.get("DEEPSEEK_API_KEY"):
            raise HTTPException(status_code=422, detail="DeepSeek is enabled but DEEPSEEK_API_KEY is unset")
        if payload.objective == "mcmm" and not payload.scenario_config:
            raise HTTPException(status_code=422, detail="The MCMM objective requires scenario_config")
        mapping_liberties = _expand_liberty_patterns(
            payload.mapping_liberties, "Mapping Liberty"
        )
        if len(mapping_liberties) > 64:
            raise HTTPException(
                status_code=422,
                detail="Mapping Liberty paths and patterns may select at most 64 files.",
            )
        timing_matches = _expand_liberty_patterns(
            [payload.timing_liberty], "Timing Liberty"
        )
        if len(timing_matches) == 1:
            timing_liberty = timing_matches[0]
        else:
            matching_mappings = [
                candidate for candidate in timing_matches if candidate in mapping_liberties
            ]
            if len(matching_mappings) == 1:
                timing_liberty = matching_mappings[0]
            else:
                examples = ", ".join(str(path) for path in timing_matches[:5])
                more = " …" if len(timing_matches) > 5 else ""
                raise HTTPException(
                    status_code=422,
                    detail=(
                        "Timing Liberty pattern matched multiple files. Select one exact timing "
                        "file, or make it match exactly one selected mapping Liberty. "
                        f"Matches: {examples}{more}"
                    ),
                )
        for resolved in [*mapping_liberties, timing_liberty]:
            if pdk and not _is_beneath(resolved, Path(pdk["root"]).resolve()):
                raise HTTPException(
                    status_code=422,
                    detail="Selected mapping/timing libraries must be inside the registered PDK root.",
                )
        if payload.scenario_config:
            scenario = Path(payload.scenario_config).expanduser().resolve()
            if not scenario.is_file():
                raise HTTPException(status_code=422, detail="scenario_config must be an existing file")
        try:
            request = payload.model_dump()
            request["mapping_liberties"] = [str(path) for path in mapping_liberties]
            request["timing_liberty"] = str(timing_liberty)
            plan = build_flow_plan(project, request, pdk)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        return store.create_plan(project["project_id"], plan)

    @application.get("/api/flows/{plan_id}")
    def get_flow_plan(plan_id: str):
        plan = store.get_plan(plan_id)
        if not plan:
            raise HTTPException(status_code=404, detail="Flow plan not found")
        return plan

    @application.post("/api/flows/{plan_id}/approve")
    def approve_flow_plan(plan_id: str):
        plan = store.get_plan(plan_id)
        if not plan:
            raise HTTPException(status_code=404, detail="Flow plan not found")
        if plan["plan"]["status"] != "ready":
            raise HTTPException(
                status_code=409,
                detail="Blocked plans cannot be approved; resolve blocking inputs and create a new plan.",
            )
        approved = store.approve_plan(plan_id)
        return approved or store.get_plan(plan_id)

    @application.post("/api/flows/{plan_id}/execute", status_code=202)
    def execute_flow_plan(plan_id: str):
        plan = store.get_plan(plan_id)
        if not plan:
            raise HTTPException(status_code=404, detail="Flow plan not found")
        if not plan["approved"]:
            raise HTTPException(status_code=409, detail="Plan requires explicit approval before execution")
        project = store.get_project(plan["project_id"])
        if not project:
            raise HTTPException(status_code=409, detail="Project no longer exists")
        try:
            return jobs.submit(plan, project)
        except (OSError, ValueError) as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @application.get("/api/jobs")
    def list_jobs(limit: int = Query(default=100, ge=1, le=1000)):
        return store.list_jobs(limit)

    @application.get("/api/jobs/{job_id}")
    def get_job(job_id: str):
        job = store.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        job["report"] = read_job_report(job)
        return job

    @application.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: str):
        job = store.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        return jobs.cancel(job_id)

    @application.get("/api/jobs/{job_id}/logs")
    def get_job_logs(job_id: str, lines: int = Query(default=200, ge=1, le=5000)):
        job = store.get_job(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        path = Path(job["log_path"]).resolve()
        if not _is_beneath(path, workspace) or not path.is_file():
            return {"job_id": job_id, "lines": []}
        try:
            content = path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:]
        except OSError as error:
            raise HTTPException(status_code=500, detail="Unable to read managed job log") from error
        job_root = path.parent
        artifact_logs = sorted(
            (
                item for item in job_root.glob("experiments/**/*.log")
                if item.is_file() and _is_beneath(item.resolve(), workspace)
            ),
            key=lambda item: item.stat().st_mtime,
            reverse=True,
        )[:10]
        for artifact in reversed(artifact_logs):
            try:
                tail = artifact.read_text(encoding="utf-8", errors="replace").splitlines()[-min(lines, 100):]
            except OSError:
                continue
            content.extend([f"--- {artifact.relative_to(job_root)} ---", *tail])
        key = os.environ.get("DEEPSEEK_API_KEY")
        if key:
            content = [line.replace(key, "[REDACTED]") for line in content]
        return {"job_id": job_id, "lines": content}

    @application.get("/api/jobs/{job_id}/events")
    async def job_events(job_id: str, request: Request, after: int = Query(default=0, ge=0)):
        if not store.get_job(job_id):
            raise HTTPException(status_code=404, detail="Job not found")

        async def stream():
            cursor = after
            while True:
                for event in store.events("job", job_id, cursor):
                    cursor = event["event_id"]
                    yield f"data: {json.dumps(event)}\n\n"
                current = store.get_job(job_id)
                if current is None or current["status"] in {"completed", "failed", "cancelled"}:
                    return
                if await request.is_disconnected():
                    return
                await asyncio.sleep(0.5)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @application.get("/api/experiments")
    def list_experiments(
        design: str | None = None,
        limit: int = Query(default=100, ge=1, le=1000),
    ):
        if not experiment_db_path.is_file():
            return []
        return ExperimentDatabase(experiment_db_path).list(design=design, limit=limit)

    @application.get("/api/experiments/compare")
    def compare_experiments(ids: list[str] = Query(min_length=2, max_length=50)):
        if not experiment_db_path.is_file():
            raise HTTPException(status_code=404, detail="Experiment history is empty")
        database = ExperimentDatabase(experiment_db_path)
        selected = []
        for experiment_id in ids:
            item = database.get(experiment_id)
            if not item:
                raise HTTPException(status_code=404, detail=f"Unknown experiment: {experiment_id}")
            selected.append(item)
        return {
            "experiments": selected,
            "comparison": [
                {
                    "experiment_id": item["experiment_id"],
                    "design": item["design"],
                    "backend": item["configuration"].get("backend"),
                    "mapping_library": item["configuration"].get("mapping_library"),
                    "status": item["status"],
                    "formal_status": (item.get("result") or {}).get("formal", {}).get("status"),
                    "results": (item.get("result") or {}).get("analysis", {}).get("results", []),
                }
                for item in selected
            ],
        }

    @application.post("/api/reports/analyze")
    def reports_analyze(payload: AnalyzeReportRequest):
        report_path = Path(payload.report).expanduser().resolve()
        allowed_roots = [ROOT / "build", workspace]
        if not report_path.is_file() or not any(
            _is_beneath(report_path, root.resolve()) for root in allowed_roots
        ):
            raise HTTPException(
                status_code=422,
                detail="Report path must be an existing file under the repository build/ or Studio workspace.",
            )
        try:
            return analyze_report(report_path)
        except (OSError, ValueError) as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @application.get("/api/reports/experiments.csv")
    def reports_experiments_csv():
        if not experiment_db_path.is_file():
            raise HTTPException(status_code=404, detail="Experiment history is empty")
        experiments = ExperimentDatabase(experiment_db_path).list(limit=10000)

        def csv_stream():
            import csv
            import io

            buffer = io.StringIO()
            fields = [
                "experiment_id", "design", "status", "backend", "mapping_library",
                "area", "delay_s", "formal_status", "created_at",
            ]
            writer = csv.DictWriter(buffer, fieldnames=fields)
            writer.writeheader()
            yield buffer.getvalue()
            for item in experiments:
                buffer.seek(0)
                buffer.truncate(0)
                result = (item.get("result") or {})
                metrics = (result.get("analysis") or {}).get("results") or [{}]
                writer.writerow(
                    {
                        "experiment_id": item["experiment_id"],
                        "design": item["design"],
                        "status": item["status"],
                        "backend": item["configuration"].get("backend"),
                        "mapping_library": item["configuration"].get("mapping_library"),
                        "area": metrics[0].get("area"),
                        "delay_s": metrics[0].get("delay"),
                        "formal_status": result.get("formal", {}).get("status"),
                        "created_at": item["created_at"],
                    }
                )
                yield buffer.getvalue()

        return StreamingResponse(
            csv_stream(),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="xai-experiments.csv"'},
        )

    @application.get("/api/system/tools")
    def system_tools():
        return tool_config.discover()

    @application.get("/api/system/resources")
    def system_resources():
        return _resource_metrics()

    @application.get("/api/ai/status")
    def ai_status():
        return {
            "provider": "DeepSeek",
            "configured": bool(os.environ.get("DEEPSEEK_API_KEY")),
            "offline_mode_available": True,
            "api_key_value": None,
        }

    return application


app = create_app()
