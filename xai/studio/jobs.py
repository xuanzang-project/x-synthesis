from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

from .store import StudioStore
from xai.experiment_manager import ExperimentDatabase


ROOT = Path(__file__).resolve().parents[2]
TERMINAL = {"completed", "failed", "cancelled"}


class JobManager:
    def __init__(
        self,
        store: StudioStore,
        root: str | Path,
        experiment_database: str | Path,
        max_workers: int = 2,
    ):
        self.store = store
        self.root = Path(root).expanduser().resolve()
        self.experiment_database = Path(experiment_database).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="xai-studio")
        self._lock = threading.RLock()
        self._processes: dict[str, subprocess.Popen] = {}
        self._futures: dict[str, Future] = {}
        self._cancel_requested: set[str] = set()

    def submit(self, plan: dict, project: dict) -> dict:
        job_root = (self.root / "jobs" / plan["plan_id"]).resolve()
        if self.root not in job_root.parents:
            raise ValueError("Invalid job workspace")
        job_root.mkdir(parents=True, exist_ok=False)
        log_path = job_root / "job.log"
        report_path = job_root / "optimization.json"
        job = self.store.create_job(
            plan["plan_id"], project["project_id"], str(log_path), str(report_path)
        )
        future = self.executor.submit(self._run, job["job_id"], plan, project, log_path, report_path)
        with self._lock:
            self._futures[job["job_id"]] = future
        return job

    def _command(
        self, job_id: str, plan: dict, project: dict, report: Path, workspace: Path
    ) -> list[str]:
        configuration = plan["plan"]["configuration"]
        command = [
            sys.executable,
            "-m",
            "xai",
            "optimize",
            "--top",
            project["top_module"],
            "--liberty",
            configuration["timing_liberty"],
            "--objective",
            configuration["objective"],
            "--max-experiments",
            str(configuration["max_experiments"]),
            "--max-parallel-jobs",
            str(configuration["max_parallel_jobs"]),
            "--workers",
            str(configuration["workers"]),
            "--timeout",
            str(configuration["timeout_seconds"]),
            "--frontend",
            configuration["frontend"],
            "--database",
            str(self.experiment_database),
            "--workspace",
            str(workspace),
            "--output",
            str(report),
            "--studio-project-id",
            project["project_id"],
            "--studio-job-id",
            job_id,
        ]
        for source in project["rtl_files"]:
            command.extend(["--rtl", source])
        for library in configuration["mapping_liberties"]:
            command.extend(["--map-liberty", library])
        for backend in configuration["backends"]:
            command.extend(["--backend", backend])
        if configuration.get("max_area") is not None:
            command.extend(["--max-area", str(configuration["max_area"])])
        if configuration.get("max_delay") is not None:
            command.extend(["--max-delay", str(configuration["max_delay"])])
        if configuration.get("scenario_config"):
            command.extend(["--scenario-config", configuration["scenario_config"]])
        constraints = project.get("constraints", {})
        if constraints.get("clock_period_ns") is not None:
            command.extend(["--clock-period", f'{constraints["clock_period_ns"]:g}ns'])
        if constraints.get("input_transition_ps") is not None:
            command.extend(["--input-slew", f'{constraints["input_transition_ps"]:g}ps'])
        if constraints.get("output_load_ff") is not None:
            command.extend(["--output-load", f'{constraints["output_load_ff"]:g}fF'])
        return command

    def _run(
        self,
        job_id: str,
        plan: dict,
        project: dict,
        log_path: Path,
        report_path: Path,
    ) -> None:
        with self._lock:
            if job_id in self._cancel_requested:
                self.store.update_job(job_id, "cancelled", "cancelled")
                return
        self.store.update_job(job_id, "running", "starting_xai")
        job_root = log_path.parent
        workspace = job_root / "experiments"
        command = self._command(job_id, plan, project, report_path, workspace)
        environment = os.environ.copy()
        environment["PYTHONPATH"] = str(ROOT) + os.pathsep + environment.get("PYTHONPATH", "")
        if not plan["plan"]["configuration"].get("enable_deepseek"):
            environment.pop("DEEPSEEK_API_KEY", None)
        process = None
        try:
            with log_path.open("w", encoding="utf-8") as output:
                process = subprocess.Popen(
                    command,
                    cwd=ROOT,
                    env=environment,
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=subprocess.STDOUT,
                    close_fds=True,
                    start_new_session=True,
                )
                with self._lock:
                    self._processes[job_id] = process
                    cancel = job_id in self._cancel_requested
                if cancel:
                    self._terminate(process)
                while True:
                    try:
                        return_code = process.wait(timeout=0.5)
                        break
                    except subprocess.TimeoutExpired:
                        experiments_path = self.experiment_database
                        if experiments_path.is_file():
                            try:
                                current = ExperimentDatabase(experiments_path).list(
                                    design=project["top_module"], limit=1000
                                )
                            except sqlite3.Error:
                                current = []
                            if (
                                (active := next(
                                    (
                                        item for item in current
                                        if item["status"] == "running"
                                        and item["configuration"].get("studio_job_id") == job_id
                                    ),
                                    None,
                                )) is not None
                            ):
                                self.store.update_job(
                                    job_id,
                                    "running",
                                    f'experiment_{active["configuration"].get("backend", "mapping")}',
                                )
            with self._lock:
                cancelled = job_id in self._cancel_requested
            if cancelled:
                self.store.update_job(job_id, "cancelled", "cancelled")
            elif return_code == 0 and report_path.is_file():
                self.store.update_job(job_id, "completed", "completed")
            else:
                error = f"XAI optimization exited with status {return_code}"
                self.store.update_job(job_id, "failed", "failed", error)
        except OSError as error:
            self.store.update_job(
                job_id, "failed", "failed", f"Could not launch the XAI job: {type(error).__name__}"
            )
        finally:
            current_job = self.store.get_job(job_id)
            if current_job and current_job["status"] == "cancelled" and self.experiment_database.is_file():
                try:
                    unfinished = [
                        item
                        for item in ExperimentDatabase(self.experiment_database).list(
                            design=project["top_module"], limit=1000
                        )
                        if item["status"] == "running"
                        and item["configuration"].get("studio_job_id") == job_id
                    ]
                    database = ExperimentDatabase(self.experiment_database)
                    for experiment in unfinished:
                        try:
                            database.finish(
                                experiment["experiment_id"],
                                {"error": "Studio job cancelled before the experiment completed."},
                                status="failed",
                            )
                        except ValueError:
                            continue
                except sqlite3.Error as error:
                    with log_path.open("a", encoding="utf-8") as output:
                        output.write(
                            f"\nStudio experiment cleanup failed: {type(error).__name__}\n"
                        )
            with self._lock:
                self._processes.pop(job_id, None)

    @staticmethod
    def _terminate(process: subprocess.Popen) -> None:
        if process.poll() is not None:
            return
        try:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
        except ProcessLookupError:
            return

    def cancel(self, job_id: str) -> dict | None:
        job = self.store.get_job(job_id)
        if job is None or job["status"] in TERMINAL:
            return job
        with self._lock:
            self._cancel_requested.add(job_id)
            future = self._futures.get(job_id)
            process = self._processes.get(job_id)
            if process is not None:
                self._terminate(process)
                self.store.update_job(job_id, "cancelled", "cancelled")
            elif future is not None and future.cancel():
                self.store.update_job(job_id, "cancelled", "cancelled")
        return self.store.get_job(job_id)

    def close(self) -> None:
        with self._lock:
            processes = list(self._processes.values())
        for process in processes:
            self._terminate(process)
        self.executor.shutdown(wait=False, cancel_futures=True)


def read_job_report(job: dict) -> dict | None:
    path = Path(job["result_path"]).resolve()
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))
