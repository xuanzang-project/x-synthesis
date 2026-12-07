from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FLOW_MANAGER = ROOT / "orchestration/flow_manager"
sys.path.insert(0, str(FLOW_MANAGER))
import tool_config

from .optimization_advisor import Objective, pareto_frontier
from .report_analyzer import analyze_report

from .agent import OptimizationAgent
from .experiment_manager import ExperimentDatabase, ExperimentWorkspace
from .tool_interface import FlowRunner


DEFAULT_DB = ROOT / "build/xai/experiments.sqlite"
DEFAULT_WORKSPACE = ROOT / "build/xai/workspaces"
DEFAULT_RTL = ROOT / "examples/alu8.v"
DEFAULT_MAPPING_LIBERTY = ROOT / "synthesis/yosys/tests/abc_new/openroad/cm_test_cells.lib"
DEFAULT_TIMING_LIBERTY = ROOT / "build/fixtures/minimal_timing.lib"


def _database(path: str | None) -> ExperimentDatabase:
    return ExperimentDatabase(path or os.environ.get("XAI_DATABASE", DEFAULT_DB))


def _print(value: dict | list) -> None:
    print(json.dumps(value, indent=2, sort_keys=True))


def _status(args) -> int:
    tools = tool_config.discover()
    db = _database(args.database)
    experiments = db.list(limit=100000)
    _print(
        {
            "xai_version": "0.1.0",
            "tools": tools,
            "deepseek_configured": bool(os.environ.get("DEEPSEEK_API_KEY")),
            "experiment_database": str(db.path),
            "experiment_count": len(experiments),
            "unfinished_count": sum(
                item["status"] in {"planned", "running"} for item in experiments
            ),
        }
    )
    return 0


def _analyze(args) -> int:
    if args.report:
        result = analyze_report(args.report)
    else:
        experiments = _database(args.database).list(design=args.design, limit=args.limit)
        analyses = [
            {
                "experiment_id": experiment["experiment_id"],
                "analysis": experiment["result"]["analysis"],
            }
            for experiment in experiments
            if experiment.get("result")
            and experiment["result"].get("analysis")
        ]
        if not analyses:
            raise ValueError(f"No analyzed experiments found for design {args.design!r}")
        result = {
            "schema_version": 1,
            "design": args.design,
            "source_kind": "experiment_history",
            "result_count": sum(
                item["analysis"]["result_count"] for item in analyses
            ),
            "experiments": analyses,
        }
    _print(result)
    return 0


def _optimize(args) -> int:
    objective = Objective(
        mode=args.objective,
        max_area=args.max_area,
        max_delay=args.max_delay,
    )
    database = _database(args.database)
    workspace = ExperimentWorkspace(args.workspace)
    runner = FlowRunner(workspace.root, timeout_seconds=args.timeout)
    agent = OptimizationAgent(
        database=database,
        workspace=workspace,
        runner=runner,
        objective=objective,
        max_experiments=args.max_experiments,
        max_parallel_jobs=args.max_parallel_jobs,
        workers=args.workers,
        frontend=args.frontend,
        stagnation_limit=args.stagnation_limit,
    )
    backends = args.backend or ["xabc", "stock-abc"]
    config = {
        "rtl": args.rtl or [DEFAULT_RTL],
        "top": args.top,
        "mapping_liberties": args.map_liberty or [DEFAULT_MAPPING_LIBERTY],
        "timing_liberty": args.liberty,
        "backends": backends,
        "scenario_config": args.scenario_config,
        "timing_workers": args.timing_workers,
        "clock_period": args.clock_period,
        "input_slew": args.input_slew,
        "output_load": args.output_load,
        "studio_project_id": args.studio_project_id,
        "studio_job_id": args.studio_job_id,
        "warnings": (
            ["Default test mapping and synthetic timing libraries are integration fixtures, not a PDK."]
            if args.map_liberty is None or args.liberty == DEFAULT_TIMING_LIBERTY
            else []
        ),
    }
    try:
        report = agent.optimize(config, args.output)
    except (OSError, ValueError, RuntimeError) as error:
        print(f"XAI optimization failed: {error}", file=sys.stderr)
        return 1
    _print({key: value for key, value in report.items() if key != "experiments"})
    return 0 if report["successful_count"] else 1


def _experiments(args) -> int:
    db = _database(args.database)
    if args.experiment_action == "list":
        _print(db.list(design=args.design, limit=args.limit))
        return 0
    experiment = db.get(args.experiment_id)
    if experiment is None:
        print(f"Unknown experiment: {args.experiment_id}", file=sys.stderr)
        return 1
    experiment["events"] = db.events(args.experiment_id)
    _print(experiment)
    return 0


def _report(args) -> int:
    db = _database(args.database)
    experiments = db.list(design=args.design, limit=args.limit)
    completed = [
        item for item in experiments
        if item["status"] == "completed" and item["result"]
    ]
    results = [
        item["result"]["analysis"]["results"][0]
        for item in completed
        if item["result"].get("analysis", {}).get("results")
    ]
    report = {
        "schema_version": 1,
        "design": args.design,
        "experiment_count": len(experiments),
        "completed_count": len(completed),
        "failed_count": sum(item["status"] == "failed" for item in experiments),
        "pareto_frontier": pareto_frontier(results),
        "experiments": experiments,
    }
    if args.output:
        path = args.output.resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _print(report)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="xai", description="Xuanzang explainable optimization tools")
    subparsers = parser.add_subparsers(dest="command", required=True)

    status = subparsers.add_parser("status", help="show tool and experiment database status")
    status.add_argument("--database", default=str(DEFAULT_DB))
    status.set_defaults(handler=_status)

    analyze = subparsers.add_parser("analyze", help="analyze a synthesis JSON or sweep CSV report")
    analyze_source = analyze.add_mutually_exclusive_group(required=True)
    analyze_source.add_argument("--report", type=Path)
    analyze_source.add_argument("--design")
    analyze.add_argument("--database", default=str(DEFAULT_DB))
    analyze.add_argument("--limit", type=int, default=100)
    analyze.set_defaults(handler=_analyze)

    for action, help_text, default_budget in (
        ("baseline", "run one measured baseline synthesis", 1),
        ("optimize", "run baseline and independent mapping experiments", 20),
    ):
        command = subparsers.add_parser(action, help=help_text)
        command.add_argument(
            "--rtl",
            type=Path,
            action="append",
            help="RTL source file; repeat for designs split across multiple files",
        )
        command.add_argument("--top", "--design", dest="top", default="alu8")
        command.add_argument("--map-liberty", type=Path, action="append")
        command.add_argument(
            "--liberty",
            type=Path,
            default=DEFAULT_TIMING_LIBERTY,
            help="timing Liberty (default is a generated smoke fixture)",
        )
        command.add_argument(
            "--backend",
            choices=("xabc", "stock-abc"),
            action="append",
            help="repeat to select allowed mapping backends",
        )
        command.add_argument(
            "--objective",
            choices=("timing", "area", "balanced", "mcmm"),
            default="balanced",
        )
        command.add_argument("--max-area", type=float)
        command.add_argument("--max-delay", type=float)
        command.add_argument("--max-experiments", type=int, default=default_budget)
        command.add_argument("--max-parallel-jobs", type=int, default=1)
        command.add_argument("--stagnation-limit", type=int, default=3)
        command.add_argument("--workers", type=int, default=4)
        command.add_argument("--timeout", type=int, default=3600)
        command.add_argument("--frontend", choices=("slang", "verilog"), default="slang")
        command.add_argument("--scenario-config", type=Path)
        command.add_argument("--timing-workers", type=int, default=1)
        command.add_argument("--clock-period")
        command.add_argument("--input-slew")
        command.add_argument("--output-load")
        command.add_argument("--studio-project-id")
        command.add_argument("--studio-job-id")
        command.add_argument("--database", default=str(DEFAULT_DB))
        command.add_argument("--workspace", default=str(DEFAULT_WORKSPACE))
        command.add_argument(
            "--output",
            type=Path,
            default=ROOT / "build/xai/optimization_report.json",
        )
        command.set_defaults(handler=_optimize)

    experiments = subparsers.add_parser("experiments", help="inspect stored experiments")
    experiment_actions = experiments.add_subparsers(dest="experiment_action", required=True)
    list_command = experiment_actions.add_parser("list")
    list_command.add_argument("--design")
    list_command.add_argument("--limit", type=int, default=100)
    list_command.add_argument("--database", default=str(DEFAULT_DB))
    list_command.set_defaults(handler=_experiments)
    show = experiment_actions.add_parser("show")
    show.add_argument("experiment_id")
    show.add_argument("--database", default=str(DEFAULT_DB))
    show.set_defaults(handler=_experiments)

    report = subparsers.add_parser("report", help="summarize historical experiments")
    report.add_argument("--design", required=True)
    report.add_argument("--limit", type=int, default=100)
    report.add_argument("--database", default=str(DEFAULT_DB))
    report.add_argument("--output", type=Path)
    report.set_defaults(handler=_report)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.handler(args)
    except (OSError, ValueError, RuntimeError) as error:
        print(f"XAI command failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
