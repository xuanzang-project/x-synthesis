from __future__ import annotations

import concurrent.futures
import json
import re
import subprocess
from pathlib import Path
from typing import Any

from ..optimization_advisor import Objective, evaluate, pareto_frontier, recommend
from ..report_analyzer import analyze_report

from .llm_client import DeepSeekClient
from .state import AgentState


ROOT = Path(__file__).resolve().parents[2]
BACKENDS = ("xabc", "stock-abc")


class OptimizationAgent:
    def __init__(
        self,
        database,
        workspace,
        runner,
        objective: Objective,
        max_experiments: int = 20,
        max_parallel_jobs: int = 1,
        workers: int = 4,
        frontend: str = "slang",
        llm_client: DeepSeekClient | None = None,
        stagnation_limit: int = 3,
    ):
        for label, value in (
            ("max_experiments", max_experiments),
            ("max_parallel_jobs", max_parallel_jobs),
            ("workers", workers),
            ("stagnation_limit", stagnation_limit),
        ):
            if value < 1:
                raise ValueError(f"{label} must be positive")
        self.database = database
        self.workspace = workspace
        self.runner = runner
        self.objective = objective
        self.max_experiments = max_experiments
        self.max_parallel_jobs = max_parallel_jobs
        self.workers = workers
        self.frontend = frontend
        self.llm_client = llm_client or DeepSeekClient()
        self.stagnation_limit = stagnation_limit
        self.state = AgentState.IDLE
        self.context: dict[str, Any] = {}
        self.history: list[dict] = []
        self.recommendations: list[dict] = []
        self.best_result: dict | None = None

    def initialize(self, config: dict[str, Any]) -> dict:
        if self.state not in {AgentState.IDLE, AgentState.COMPLETED}:
            raise RuntimeError(f"Cannot initialize agent from state {self.state}")
        self.state = AgentState.VALIDATING
        try:
            configured_rtl = config["rtl"]
            rtl_sources = (
                configured_rtl
                if isinstance(configured_rtl, (list, tuple))
                else [configured_rtl]
            )
            rtl_sources = [Path(source).expanduser().resolve() for source in rtl_sources]
            liberty = Path(config["timing_liberty"]).expanduser().resolve()
            map_liberties = [Path(path).expanduser().resolve() for path in config["mapping_liberties"]]
            top = config.get("top")
            if not isinstance(top, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", top):
                raise ValueError("top must be a valid Verilog module identifier")
            if not rtl_sources:
                raise ValueError("At least one RTL source file is required")
            if len(set(rtl_sources)) != len(rtl_sources):
                raise ValueError("RTL source files must not contain duplicates")
            for rtl_source in rtl_sources:
                if not rtl_source.is_file():
                    raise FileNotFoundError(f"RTL source does not exist: {rtl_source}")
            if not liberty.is_file():
                raise FileNotFoundError(f"Timing Liberty does not exist: {liberty}")
            if not map_liberties:
                raise ValueError("At least one mapping Liberty is required")
            for path in map_liberties:
                if not path.is_file():
                    raise FileNotFoundError(f"Mapping Liberty does not exist: {path}")
            backends = config.get("backends", ["xabc", "stock-abc"])
            if not isinstance(backends, list) or not backends:
                raise ValueError("backends must be a non-empty list")
            if any(backend not in BACKENDS for backend in backends):
                raise ValueError("backends may contain only xabc and stock-abc")
            if len(set(backends)) != len(backends):
                raise ValueError("backends must not contain duplicates")
            scenario_config = config.get("scenario_config")
            if scenario_config is not None:
                scenario_config = Path(scenario_config).expanduser().resolve()
                if not scenario_config.is_file():
                    raise FileNotFoundError(
                        f"MMMC scenario file does not exist: {scenario_config}"
                    )
            if self.objective.mode == "mcmm" and scenario_config is None:
                raise ValueError("The mcmm objective requires a scenario_config file")
            timing_workers = config.get("timing_workers", 1)
            if not isinstance(timing_workers, int) or timing_workers < 1:
                raise ValueError("timing_workers must be a positive integer")
            self.context = {
                **config,
                "rtl": rtl_sources[0] if len(rtl_sources) == 1 else rtl_sources,
                "timing_liberty": liberty,
                "mapping_liberties": map_liberties,
                "backends": backends,
                "scenario_config": scenario_config,
                "top": top,
                "timing_workers": timing_workers,
                "clock_period": config.get("clock_period"),
                "input_slew": config.get("input_slew"),
                "output_load": config.get("output_load"),
            }
            self.state = AgentState.ANALYZING
            return self.context
        except Exception:
            self.state = AgentState.FAILED
            raise

    def analyze(self, report: dict | Path) -> dict:
        self.state = AgentState.ANALYZING
        return analyze_report(report)

    def propose_experiment(self, analysis: dict) -> list[dict]:
        self.state = AgentState.PLANNING
        deterministic = recommend(
            analysis,
            self.database.list(design=self.context["top"]),
            objective=self.objective.mode,
        )
        try:
            llm_recommendations = self.llm_client.recommend(analysis)
        except RuntimeError as error:
            llm_recommendations = []
            self.context.setdefault("warnings", []).append(
                f"Optional DeepSeek recommendation unavailable: {error}"
            )
        self.recommendations = llm_recommendations + deterministic
        if self.history and self.history[0].get("experiment_id"):
            self.database.record_event(
                self.history[0]["experiment_id"],
                "recommendations",
                {"items": self.recommendations},
            )
        return self.recommendations

    def execute_experiment(
        self,
        configuration: dict,
        parent_id: str | None = None,
        update_state: bool = True,
    ) -> dict:
        experiment_id = self.database.create(
            design=self.context["top"],
            configuration=configuration,
            parent_id=parent_id,
            source_revision=self._source_revision(),
        )
        self.database.start(experiment_id)
        if update_state:
            self.state = AgentState.EXECUTING
        try:
            output = self.workspace.create(experiment_id)
            if self.context["scenario_config"]:
                report = self.runner.run_mcmm(
                    rtl=self.context["rtl"],
                    top=self.context["top"],
                    mapping_liberty=configuration["mapping_library"],
                    backend=configuration["backend"],
                    scenarios=self.context["scenario_config"],
                    out=output,
                    frontend=self.frontend,
                    mapping_workers=self.workers,
                    timing_workers=self.context.get("timing_workers", 1),
                )
            else:
                report = self.runner.run_mapping(
                    rtl=self.context["rtl"],
                    top=self.context["top"],
                    mapping_liberty=configuration["mapping_library"],
                    timing_liberty=self.context["timing_liberty"],
                    backend=configuration["backend"],
                    out=output,
                    workers=self.workers,
                    frontend=self.frontend,
                    clock_period=self.context.get("clock_period"),
                    input_slew=self.context.get("input_slew"),
                    output_load=self.context.get("output_load"),
                )
            if update_state:
                self.state = AgentState.EVALUATING
            analysis = self.analyze(report)
            metrics = analysis["results"][0]
            if self.context["scenario_config"]:
                scenario_results = [
                    item for item in analysis["results"] if item.get("delay") is not None
                ]
                worst_scenario = max(
                    scenario_results, key=lambda item: item["delay"], default=None
                )
                metrics["delay"] = (
                    worst_scenario["delay"] if worst_scenario is not None else None
                )
                metrics["critical_path"]["delay"]["value"] = metrics["delay"]
                metrics["worst_case_corner"] = (
                    worst_scenario["metrics"]["timing_corner"]["value"]
                    if worst_scenario is not None
                    else None
                )
                metrics["mcmm_corner_results"] = [
                    {
                        "corner": item["metrics"]["timing_corner"]["value"],
                        "delay": item["delay"],
                        "setup_slack": item["critical_path"]["worst_setup_slack"]["value"],
                    }
                    for item in analysis["results"]
                ]
                mapped_netlist = report["mapping"]["mapping_artifacts"]["mapped_netlist"]
            else:
                mapped_netlist = report["artifacts"]["mapped_netlist"]
            if update_state:
                self.state = AgentState.VERIFYING
            try:
                formal = self.runner.verify_equivalence(
                    rtl=self.context["rtl"],
                    top=self.context["top"],
                    mapping_liberty=configuration["mapping_library"],
                    mapped_netlist=mapped_netlist,
                    out=output / "formal",
                    frontend=self.frontend,
                )
            except (OSError, ValueError, RuntimeError) as error:
                formal = {"status": "failed", "error": str(error)}
            metrics["status"] = (
                formal["status"]
                if report.get("status", "passed") == "passed"
                else "failed"
            )
            evaluation = evaluate(metrics, self.objective)
            if metrics["status"] != "passed":
                evaluation["feasible"] = False
                evaluation["status"] = "run_failed_or_unproven"
            record = {
                "experiment_id": experiment_id,
                "configuration": configuration,
                "report": report,
                "analysis": analysis,
                "evaluation": evaluation,
                "formal": formal,
                "status": "completed",
                "why_proposed": configuration.get(
                    "why_proposed",
                    "Independent mapping candidate selected from the explicitly configured backend/library set.",
                ),
                "proposal": configuration.get("proposal"),
                "decision": "pending_comparison",
            }
            self.database.finish(experiment_id, record, "completed")
            self.database.record_event(experiment_id, "analysis", analysis)
            self.database.record_event(experiment_id, "formal_verification", formal)
            self.database.record_event(experiment_id, "evaluation", evaluation)
            return record
        except (OSError, ValueError, RuntimeError) as error:
            self.database.finish(
                experiment_id,
                {"error": str(error), "configuration": configuration},
                "failed",
            )
            return {
                "experiment_id": experiment_id,
                "configuration": configuration,
                "status": "failed",
                "error": str(error),
                "analysis": None,
                "evaluation": None,
            }

    def evaluate(self, records: list[dict]) -> dict:
        baseline = next(
            (item for item in records if item.get("configuration", {}).get("strategy") == "baseline"),
            None,
        )
        baseline_metrics = (
            (baseline.get("analysis", {}).get("results") or [{}])[0]
            if baseline and baseline.get("analysis")
            else {}
        )
        for record in records:
            result_metrics = (
                (record.get("analysis", {}).get("results") or [{}])[0]
                if record.get("analysis")
                else {}
            )
            changes = {}
            for name in ("area", "delay"):
                base_value = baseline_metrics.get(name)
                result_value = result_metrics.get(name)
                delta = (
                    result_value - base_value
                    if base_value is not None and result_value is not None
                    else None
                )
                if delta is None:
                    outcome = "unavailable"
                elif delta < 0:
                    outcome = "improved"
                elif delta > 0:
                    outcome = "regressed"
                else:
                    outcome = "unchanged"
                changes[name] = {
                    "baseline": base_value,
                    "result": result_value,
                    "delta": delta,
                    "outcome": outcome,
                }
            if result_metrics:
                record["comparison_to_baseline"] = {
                    "baseline_experiment_id": baseline.get("experiment_id") if baseline else None,
                    "metrics": changes,
                }
        passed = [
            item
            for item in records
            if item.get("status") == "completed"
            and item.get("formal", {}).get("status") == "passed"
            and (item.get("analysis", {}).get("results") or [{}])[0].get("status") == "passed"
        ]
        metrics = []
        for item in passed:
            if item.get("analysis") and item["analysis"].get("results"):
                result = item["analysis"]["results"][0]
                result["experiment_id"] = item["experiment_id"]
                metrics.append(result)
        frontier = pareto_frontier(metrics)
        ranked = sorted(
            (
                item for item in passed
                if item.get("evaluation", {}).get("feasible")
                and item.get("evaluation", {}).get("score") is not None
            ),
            key=lambda item: item["evaluation"]["score"],
        )
        self.best_result = ranked[0] if ranked else None
        if self.best_result:
            self.best_result["decision"] = "selected_by_measured_objective"
        for record in records:
            if record.get("status") == "failed":
                record["decision"] = "rejected_execution_failed"
            elif record.get("formal", {}).get("status") != "passed":
                record["decision"] = "rejected_formal_equivalence_not_proven"
            elif (record.get("analysis", {}).get("results") or [{}])[0].get("status") != "passed":
                record["decision"] = "rejected_synthesis_or_timing_failure"
            elif record is not self.best_result:
                record["decision"] = "retained_as_experiment; not selected as objective best"
        return {
            "best_experiment_id": self.best_result["experiment_id"] if self.best_result else None,
            "pareto_frontier": [
                {
                    "design": item.get("design"),
                    "mapping_backend": item.get("mapping_backend"),
                    "mapping_library": item.get("mapping_library"),
                    "area": item.get("area"),
                    "delay": item.get("delay"),
                }
                for item in frontier
            ],
            "evaluated_count": len(records),
            "successful_count": len(passed),
            "formal_failed_count": sum(
                item.get("formal", {}).get("status") != "passed"
                and item.get("status") == "completed"
                for item in records
            ),
            "run_failed_count": sum(
                item.get("status") == "failed"
                or (item.get("analysis", {}).get("results") or [{}])[0].get("status") != "passed"
                for item in records
            ),
        }

    def next_iteration(self, records: list[dict]) -> list[dict]:
        self.state = AgentState.PLANNING
        candidates = []
        preferred_strategy = next(
            (
                item["strategy"]
                for item in self.recommendations
                if item.get("strategy") in {"compare_backends", "alternate_mapping_library"}
            ),
            "compare_backends",
        )
        baseline_library = str(self.context["mapping_liberties"][0])
        baseline_backend = self.context["backends"][0]
        for library in self.context["mapping_liberties"]:
            for backend in self.context["backends"]:
                if preferred_strategy == "compare_backends":
                    priority = 0 if backend != baseline_backend else 1
                else:
                    priority = 0 if str(library) != baseline_library else 1
                proposal = next(
                    (
                        item
                        for item in self.recommendations
                        if item.get("strategy") == preferred_strategy
                    ),
                    None,
                )
                configuration = {
                    "mapping_library": str(library),
                    "backend": backend,
                    "workers": self.workers,
                    "objective": self.objective.mode,
                    "strategy": "independent_mapping",
                    "proposal": proposal,
                    "proposal_priority": priority,
                    "why_proposed": (
                        f"Evaluate {backend} using {library.name} against the measured baseline."
                    ),
                }
                for key in ("studio_project_id", "studio_job_id"):
                    if self.context.get(key):
                        configuration[key] = self.context[key]
                if not any(
                    item.get("configuration", {}).get("mapping_library") == str(library)
                    and item.get("configuration", {}).get("backend") == backend
                    for item in records
                ):
                    candidates.append(configuration)
        return sorted(
            candidates,
            key=lambda item: (
                item["proposal_priority"],
                item["mapping_library"],
                item["backend"],
            ),
        )

    def generate_report(self, records: list[dict], output: str | Path | None = None) -> dict:
        evaluation = self.evaluate(records)
        result = {
            "schema_version": 1,
            "design": self.context.get("top"),
            "status": "completed" if records else "no_experiments",
            "objective": {
                "mode": self.objective.mode,
                "max_area": self.objective.max_area,
                "max_delay": self.objective.max_delay,
            },
            "state": AgentState.COMPLETED.value,
            "recommendations": self.recommendations,
            "experiments": records,
            **evaluation,
            "limitations": [
                "XSTA metrics are pre-layout estimates and do not model routed parasitics.",
                "Power, fanout, and logic depth are unavailable unless separately provided.",
                "The built-in equivalence gate currently accepts combinational designs only; sequential designs require explicit reset/initial-state assumptions and a separate proof setup.",
                "LLM recommendations are hypotheses only; acceptance depends on measured reports.",
            ],
            "warnings": self.context.get("warnings", []),
        }
        if records and evaluation["successful_count"] == 0:
            result["status"] = "failed"
        self.state = AgentState.COMPLETED
        if output:
            path = Path(output).expanduser().resolve()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return result

    def optimize(self, config: dict[str, Any], output: str | Path | None = None) -> dict:
        self.initialize(config)
        baseline_config = {
            "mapping_library": str(self.context["mapping_liberties"][0]),
            "backend": self.context["backends"][0],
            "workers": self.workers,
            "objective": self.objective.mode,
            "strategy": "baseline",
            "why_proposed": "Establish a measured baseline before comparing candidate mappings.",
        }
        for key in ("studio_project_id", "studio_job_id"):
            if self.context.get(key):
                baseline_config[key] = self.context[key]
        baseline = self.execute_experiment(baseline_config)
        self.history = [baseline]
        if baseline.get("analysis"):
            self.propose_experiment(baseline["analysis"])
        self.evaluate(self.history)
        stagnation = 0
        previous_best = (
            self.best_result.get("evaluation", {}).get("score")
            if self.best_result
            else None
        )
        while len(self.history) < self.max_experiments:
            candidates = self.next_iteration(self.history)
            if not candidates:
                break
            remaining = self.max_experiments - len(self.history)
            batch = candidates[: min(self.max_parallel_jobs, remaining)]
            if len(batch) == 1:
                completed = [
                    self.execute_experiment(
                        batch[0], baseline["experiment_id"], update_state=True
                    )
                ]
            else:
                self.state = AgentState.EXECUTING
                with concurrent.futures.ThreadPoolExecutor(
                    max_workers=min(self.max_parallel_jobs, len(batch))
                ) as pool:
                    futures = [
                        pool.submit(
                            self.execute_experiment,
                            candidate,
                            baseline["experiment_id"],
                            False,
                        )
                        for candidate in batch
                    ]
                    completed = [future.result() for future in futures]
                self.state = AgentState.EVALUATING
            self.history.extend(completed)
            self.evaluate(self.history)
            current_score = (
                self.best_result.get("evaluation", {}).get("score")
                if self.best_result
                else None
            )
            if current_score is not None and (
                previous_best is None or current_score < previous_best
            ):
                stagnation = 0
                previous_best = current_score
            else:
                stagnation += len(batch)
            if self.best_result:
                self.propose_experiment(self.best_result["analysis"])
            if stagnation >= self.stagnation_limit:
                break
        return self.generate_report(self.history, output)

    @staticmethod
    def _source_revision() -> str | None:
        try:
            result = subprocess.run(
                ["git", "-C", str(ROOT), "rev-parse", "HEAD"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        return result.stdout.strip() if result.returncode == 0 else None
