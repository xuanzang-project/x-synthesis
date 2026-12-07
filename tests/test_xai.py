import csv
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from xai.agent import OptimizationAgent
from xai.agent.llm_client import DeepSeekClient, LLMError
from xai.experiment_manager import ExperimentDatabase, ExperimentWorkspace
from xai.experiment_manager.history import summarize_history
from xai.optimization_advisor import Objective, evaluate, pareto_frontier, recommend
from xai.report_analyzer import analyze_report, parse_timing_text
from xai.tool_interface import FlowRunner
from xai.cli import build_parser
from orchestration.flow_manager.flow import rtl_read_commands


class ReportAnalyzerTests(unittest.TestCase):
    def test_cli_accepts_repeated_rtl_options(self):
        args = build_parser().parse_args(
            ["optimize", "--rtl", "top.v", "--rtl", "child.sv", "--top", "selected_top"]
        )
        self.assertEqual(args.rtl, [Path("top.v"), Path("child.sv")])
        self.assertEqual(args.top, "selected_top")

    def test_verilog_frontend_reads_all_mixed_rtl_sources(self):
        commands = rtl_read_commands(
            [Path("/design/top.v"), Path("/design/child.sv")],
            "selected_top",
            "verilog",
        )
        self.assertIn('read_verilog "/design/top.v";', commands)
        self.assertIn('read_verilog -sv "/design/child.sv";', commands)

    def test_json_analysis_preserves_unavailable_metrics(self):
        result = analyze_report(
            {
                "design": "alu8",
                "mapping_backend": "xabc",
                "liberty": {"mapping": "cells.lib"},
                "synthesis_statistics": {
                    "mapped_cell_count": 4,
                    "cell_area": 12.5,
                    "cell_count_by_type": {"AND2": 2, "BUF_X1": 2},
                },
                "timing": {
                    "critical_path_delay_s": 1.5e-9,
                    "worst_setup_slack_s": None,
                    "power_estimate_w": None,
                },
            }
        )
        item = result["results"][0]
        self.assertEqual(item["area"], 12.5)
        self.assertEqual(item["delay"], 1.5e-9)
        self.assertEqual(item["metrics"]["buffer_count"]["value"], 2)
        self.assertEqual(item["metrics"]["fanout"]["quality"], "unavailable")
        self.assertIsNone(item["metrics"]["power"]["value"])
        self.assertEqual(item["confidence"], 0.75)

    def test_sweep_csv_analysis(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "sweep.csv"
            with path.open("w", newline="", encoding="utf-8") as output:
                writer = csv.DictWriter(
                    output,
                    fieldnames=[
                        "design", "mapping_backend", "mapping_liberty",
                        "mapping_library_name", "status", "cell_area",
                        "mapped_cell_count", "cell_count_by_type",
                        "critical_path_delay_s", "worst_setup_slack_s",
                    ],
                )
                writer.writeheader()
                writer.writerow(
                    {
                        "design": "alu8",
                        "mapping_backend": "xabc",
                        "mapping_liberty": "fast.lib",
                        "mapping_library_name": "fast",
                        "status": "passed",
                        "cell_area": "8.0",
                        "mapped_cell_count": "3",
                        "cell_count_by_type": '{"NAND2":3}',
                        "critical_path_delay_s": "1e-09",
                        "worst_setup_slack_s": "-1e-10",
                    }
                )
            result = analyze_report(path)
        item = result["results"][0]
        self.assertEqual(item["mapping_library_name"], "fast")
        self.assertEqual(item["metrics"]["cell_distribution"]["value"], {"NAND2": 3})
        self.assertEqual(item["bottlenecks"][0]["metric"], "timing")

    def test_timing_text_parser_does_not_invent_missing_values(self):
        parsed = parse_timing_text("Data arrival: 250 ps\n")
        self.assertEqual(parsed["critical_path_delay_s"], 250e-12)
        self.assertIsNone(parsed["worst_setup_slack_s"])

    def test_timing_text_can_be_analyzed_directly(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "timing.txt"
            path.write_text(
                "Data arrival: 150 ps\nSetup slack: 25 ps\n", encoding="utf-8"
            )
            analysis = analyze_report(path)
        self.assertEqual(analysis["source_kind"], "xsta_timing_text")
        self.assertEqual(analysis["results"][0]["delay"], 150e-12)

    def test_mmmc_json_is_analyzed_per_corner(self):
        result = analyze_report(
            {
                "design": "alu8",
                "execution_mode": "single_common_mapped_netlist",
                "mapping": {
                    "backend": "xabc",
                    "mapping_liberty": "mapping.lib",
                    "synthesis_statistics": {
                        "cell_area": 7,
                        "mapped_cell_count": 2,
                        "cell_count_by_type": {"AND2": 2},
                    },
                },
                "scenarios": [
                    {
                        "corner": "ss",
                        "mode": "functional",
                        "result": {
                            "timing": {"critical_path_delay_s": 3e-9},
                        },
                    },
                    {
                        "corner": "ff",
                        "mode": "functional",
                        "result": {
                            "timing": {"critical_path_delay_s": 1e-9},
                        },
                    },
                ],
            }
        )
        self.assertEqual(
            [item["metrics"]["timing_corner"]["value"] for item in result["results"]],
            ["ss", "ff"],
        )
        self.assertEqual([item["delay"] for item in result["results"]], [3e-9, 1e-9])

    def test_malformed_report_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "report.json"
            path.write_text("[]", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "root must be an object"):
                analyze_report(path)


class AdvisorTests(unittest.TestCase):
    def test_objective_respects_missing_metrics_and_constraints(self):
        objective = Objective(mode="timing", max_area=20, max_delay=2e-9)
        self.assertTrue(evaluate({"area": 10, "delay": 1e-9}, objective)["feasible"])
        result = evaluate({"area": None, "delay": 1e-9}, objective)
        self.assertFalse(result["feasible"])
        self.assertIn("area", result["missing_metrics"])
        with self.assertRaises(ValueError):
            Objective(mode="power")

    def test_pareto_frontier_and_deterministic_recommendations(self):
        points = [
            {"area": 10, "delay": 3, "status": "passed"},
            {"area": 11, "delay": 4, "status": "passed"},
            {"area": 8, "delay": 5, "status": "passed"},
            {"area": 1, "delay": 1, "status": "failed"},
        ]
        self.assertEqual(len(pareto_frontier(points)), 2)
        recommendation = recommend({"results": [{"delay": 3}]})[0]
        self.assertEqual(recommendation["evidence_status"], "theoretical_not_experimentally_validated")
        self.assertEqual(recommendation["strategy"], "compare_backends")

    def test_historical_summary_uses_only_completed_records_and_available_metrics(self):
        summary = summarize_history(
            [
                {
                    "design": "alu8",
                    "status": "completed",
                    "configuration": {"backend": "xabc", "mapping_library": "cells.lib"},
                    "result": {
                        "formal": {"status": "passed"},
                        "analysis": {"results": [{"area": 10, "delay": 2e-9}]},
                    },
                },
                {
                    "design": "alu8",
                    "status": "completed",
                    "configuration": {"backend": "xabc", "mapping_library": "cells.lib"},
                    "result": {
                        "formal": {"status": "failed"},
                        "analysis": {"results": [{"area": 2, "delay": 1e-9}]},
                    },
                },
            ],
            design="alu8",
        )
        self.assertEqual(summary[0]["formal_pass_count"], 1)
        self.assertEqual(summary[0]["median_area"], 10)
        self.assertEqual(summary[0]["median_delay_s"], 2e-9)


class DeepSeekTests(unittest.TestCase):
    def test_offline_mode_needs_no_api_key(self):
        with mock.patch.dict("os.environ", {"DEEPSEEK_API_KEY": ""}):
            client = DeepSeekClient(retries=0)
        self.assertFalse(client.available)
        self.assertEqual(client.recommend({"design": "alu8"}), [])

    def test_recommendation_schema_rejects_arbitrary_strategies(self):
        item = {
            "hypothesis": "Try a mapper",
            "target_metric": "delay",
            "expected_effect": "May change delay.",
            "risk": "May regress area.",
            "strategy": "execute_shell",
            "validation_method": "Measure results.",
            "confidence": 0.5,
        }
        with self.assertRaisesRegex(LLMError, "unsupported strategy"):
            DeepSeekClient._validate({"recommendations": [item]})

    def test_request_does_not_leak_key_in_errors(self):
        with mock.patch.dict("os.environ", {"DEEPSEEK_API_KEY": "sensitive-test-key"}):
            client = DeepSeekClient(retries=0)
        error = __import__("urllib.error", fromlist=["HTTPError"]).HTTPError(
            "https://api.deepseek.com", 401, "unauthorized", {}, None
        )
        with mock.patch("urllib.request.urlopen", side_effect=error):
            with self.assertRaises(LLMError) as caught:
                client.recommend({"design": "alu8"})
        self.assertNotIn("sensitive-test-key", str(caught.exception))

    def test_mock_openai_compatible_response_is_parsed_and_validated(self):
        with mock.patch.dict("os.environ", {"DEEPSEEK_API_KEY": "mock-key"}):
            client = DeepSeekClient(retries=0)
        recommendation = {
            "hypothesis": "Try an alternate mapper",
            "target_metric": "delay",
            "expected_effect": "Delay may change.",
            "risk": "Area may regress.",
            "strategy": "compare_backends",
            "validation_method": "Compare measured outputs.",
            "confidence": 0.4,
        }

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return json.dumps(
                    {
                        "choices": [
                            {
                                "message": {
                                    "content": json.dumps(
                                        {"recommendations": [recommendation]}
                                    )
                                }
                            }
                        ]
                    }
                ).encode()

        with mock.patch("urllib.request.urlopen", return_value=Response()) as urlopen:
            result = client.recommend({"design": "alu8"})
        self.assertEqual(result[0]["strategy"], "compare_backends")
        self.assertEqual(
            urlopen.call_args.args[0].get_header("Authorization"),
            "Bearer mock-key",
        )
        self.assertEqual(
            result[0]["evidence_status"],
            "theoretical_not_experimentally_validated",
        )


class ExperimentDatabaseTests(unittest.TestCase):
    def test_experiment_history_is_append_only_and_results_cannot_be_overwritten(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            database = ExperimentDatabase(Path(temp_dir) / "experiments.sqlite")
            experiment_id = database.create("alu8", {"backend": "xabc"})
            database.start(experiment_id)
            database.record_event(experiment_id, "analysis", {"area": 3})
            database.finish(experiment_id, {"status": "passed"})
            with self.assertRaisesRegex(ValueError, "immutable"):
                database.finish(experiment_id, {"status": "replaced"})
            stored = database.get(experiment_id)
            self.assertEqual(stored["result"], {"status": "passed"})
            self.assertEqual(
                [event["event_type"] for event in database.events(experiment_id)],
                ["planned", "started", "analysis", "completed"],
            )

    def test_workspace_rejects_invalid_identifier(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            workspace = ExperimentWorkspace(temp_dir)
            with self.assertRaisesRegex(ValueError, "identifier"):
                workspace.create("../outside")
            path = workspace.create("EXP-" + "a" * 32)
            self.assertTrue(workspace.contains(path))


class FlowRunnerTests(unittest.TestCase):
    def test_flow_command_timeout_is_reported(self):
        sys.path.insert(0, str(ROOT / "orchestration/flow_manager"))
        import flow

        with tempfile.TemporaryDirectory() as temp_dir:
            log = Path(temp_dir) / "flow.log"
            expired = subprocess.TimeoutExpired(["mock-tool"], 1)
            with mock.patch("flow.subprocess.run", side_effect=expired):
                with self.assertRaisesRegex(RuntimeError, "exceeded timeout"):
                    flow._run_logged(["mock-tool"], Path(temp_dir), log, 1)

    def test_output_must_be_contained_under_workspace(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            runner = FlowRunner(root / "workspace", timeout_seconds=17)
            outside = root / "outside"
            with self.assertRaisesRegex(ValueError, "under the configured"):
                runner.run_mapping(
                    rtl=root / "rtl.v",
                    top="alu8",
                    mapping_liberty=root / "map.lib",
                    timing_liberty=root / "timing.lib",
                    backend="xabc",
                    out=outside,
                )

    def test_runner_uses_only_fixed_flow_api_and_propagates_timeout(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            inputs = [root / name for name in ("alu.v", "map.lib", "timing.lib")]
            for path in inputs:
                path.write_text("input\n", encoding="utf-8")
            runner = FlowRunner(root / "workspace", timeout_seconds=17)
            output = root / "workspace" / ("EXP-" + "a" * 32)
            output.mkdir()
            with mock.patch("flow.run_flow", return_value={"status": "passed"}) as run:
                result = runner.run_mapping(
                    rtl=inputs[0],
                    top="alu8",
                    mapping_liberty=inputs[1],
                    timing_liberty=inputs[2],
                    backend="xabc",
                    out=output,
                )
            self.assertEqual(result["status"], "passed")
            self.assertEqual(run.call_args.kwargs["timeout_seconds"], 17)

    def test_runner_rejects_uncontrolled_backend(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            runner = FlowRunner(Path(temp_dir) / "workspace")
            with self.assertRaisesRegex(ValueError, "backend must be"):
                runner.run_mapping(
                    rtl="rtl.v",
                    top="alu8",
                    mapping_liberty="map.lib",
                    timing_liberty="timing.lib",
                    backend="arbitrary",
                    out=Path(temp_dir) / "workspace" / "out",
                )

    def test_runner_wires_mapping_override_into_common_mapped_mmmc(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            workspace_root = root / "workspace"
            out = workspace_root / "run"
            out.mkdir(parents=True)
            inputs = [root / name for name in ("alu.v", "map.lib", "scenarios.json")]
            for path in inputs:
                path.write_text("{}\n", encoding="utf-8")
            runner = FlowRunner(workspace_root, timeout_seconds=13)
            with mock.patch("manager.run_manager", return_value={"status": "passed"}) as run:
                result = runner.run_mcmm(
                    rtl=inputs[0],
                    top="alu8",
                    mapping_liberty=inputs[1],
                    backend="xabc",
                    scenarios=inputs[2],
                    out=out,
                    mapping_workers=4,
                    timing_workers=2,
                )
            self.assertEqual(result["status"], "passed")
            self.assertEqual(run.call_args.kwargs["mapping_workers_override"], 4)
            self.assertEqual(run.call_args.kwargs["max_workers_override"], 2)
            self.assertEqual(run.call_args.kwargs["timeout_seconds"], 13)


class AgentTests(unittest.TestCase):
    def test_comparison_marks_missing_baseline_metrics_unavailable(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            agent = OptimizationAgent(
                ExperimentDatabase(root / "db.sqlite"),
                ExperimentWorkspace(root / "work"),
                mock.Mock(),
                Objective("balanced"),
            )
            records = [
                {
                    "experiment_id": "baseline",
                    "status": "completed",
                    "configuration": {"strategy": "baseline"},
                    "formal": {"status": "passed"},
                    "analysis": {"results": [{"status": "passed", "area": None, "delay": None}]},
                },
                {
                    "experiment_id": "candidate",
                    "status": "completed",
                    "configuration": {"strategy": "candidate"},
                    "formal": {"status": "passed"},
                    "analysis": {"results": [{"status": "passed", "area": 10, "delay": 1e-9}]},
                },
            ]
            agent.evaluate(records)
            self.assertEqual(
                records[1]["comparison_to_baseline"]["metrics"]["area"]["outcome"],
                "unavailable",
            )

    def test_runs_measured_baseline_and_independent_candidate(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            rtl = root / "alu.v"
            timing = root / "timing.lib"
            mapping = [root / "fast.lib", root / "small.lib"]
            for path in [rtl, timing, *mapping]:
                path.write_text("available\n", encoding="utf-8")
            database = ExperimentDatabase(root / "history.sqlite")
            workspace = ExperimentWorkspace(root / "runs")

            class Runner:
                def run_mapping(self, **kwargs):
                    candidate = kwargs["backend"] == "stock-abc"
                    area = 9 if candidate else 10
                    delay = 0.9e-9 if candidate else 1e-9
                    return {
                        "design": "alu8",
                        "mapping_backend": kwargs["backend"],
                        "liberty": {"mapping": str(kwargs["mapping_liberty"])},
                        "synthesis_statistics": {
                            "cell_area": area,
                            "mapped_cell_count": 4,
                            "cell_count_by_type": {"NAND2": 4},
                        },
                        "timing": {"critical_path_delay_s": delay},
                        "artifacts": {"mapped_netlist": str(root / "mapped.json")},
                    }

                def verify_equivalence(self, **kwargs):
                    return {"status": "passed", "method": "test proof"}

            agent = OptimizationAgent(
                database,
                workspace,
                Runner(),
                Objective("balanced"),
                max_experiments=2,
                max_parallel_jobs=2,
            )
            report = agent.optimize(
                {
                    "rtl": rtl,
                    "top": "alu8",
                    "mapping_liberties": mapping,
                    "timing_liberty": timing,
                    "backends": ["xabc", "stock-abc"],
                }
            )
            self.assertEqual(report["successful_count"], 2)
            self.assertEqual(report["state"], "completed")
            self.assertEqual(len(database.list("alu8")), 2)
            self.assertEqual(report["best_experiment_id"], report["experiments"][1]["experiment_id"])
            self.assertEqual(report["pareto_frontier"][0]["area"], 9)
            self.assertEqual(report["experiments"][0]["formal"]["status"], "passed")

    def test_mcmm_objective_requires_scenario_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            rtl, timing, mapping = root / "rtl.v", root / "timing.lib", root / "map.lib"
            for path in (rtl, timing, mapping):
                path.write_text("available\n", encoding="utf-8")
            agent = OptimizationAgent(
                ExperimentDatabase(root / "db.sqlite"),
                ExperimentWorkspace(root / "work"),
                mock.Mock(),
                Objective("mcmm"),
            )
            with self.assertRaisesRegex(ValueError, "scenario_config"):
                agent.initialize(
                    {
                        "rtl": rtl,
                        "top": "alu8",
                        "mapping_liberties": [mapping],
                        "timing_liberty": timing,
                    }
                )


if __name__ == "__main__":
    unittest.main()
