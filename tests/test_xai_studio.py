import tempfile
import unittest
import subprocess
import sys
from pathlib import Path
from unittest import mock

try:
    import fastapi
    import httpx
    import pydantic
except ImportError as error:
    raise unittest.SkipTest(
        "Install requirements-xai-studio.txt to run XAI Studio tests"
    ) from error

from fastapi.testclient import TestClient

from xai.studio.app import create_app
from xai.studio.architecture import analyze_rtl
from xai.studio.constraints import validate_constraints
from xai.studio.jobs import JobManager
from xai.studio.models import ConstraintSpec
from xai.studio.pdk import scan_pdk
from xai.studio.store import StudioStore


LIBERTY = """library (studio_test) {
  time_unit : "1ns";
  operating_conditions (tt) {
    process : 1.0;
    voltage : 1.0;
    temperature : 25;
  }
  cell (BUF_X1) {
    area : 1.0;
    pin (A) { direction : input; }
    pin (Y) { direction : output; function : "A"; }
  }
}
"""


class PDKScannerTests(unittest.TestCase):
    def test_scans_and_hashes_liberty_without_modifying_pdk(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            liberty = root / "lib" / "typical.lib"
            liberty.parent.mkdir()
            liberty.write_text(LIBERTY, encoding="utf-8")
            before = liberty.read_bytes()
            inventory = scan_pdk("test-pdk", root)
            self.assertEqual(inventory["validation_status"], "inventory_only")
            self.assertEqual(inventory["resource_count"], 1)
            item = inventory["libraries"][0]
            self.assertEqual(item["parse_status"], "parsed")
            self.assertTrue(item["sha256"])
            self.assertEqual(item["compatibility_status"], "unverified")
            self.assertEqual(inventory["timing_corners"][0]["operating_condition"], "tt")
            self.assertEqual(liberty.read_bytes(), before)

    def test_skips_symlinked_directories(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "pdk"
            external = Path(temporary) / "outside"
            root.mkdir()
            external.mkdir()
            (external / "hidden.lib").write_text(LIBERTY, encoding="utf-8")
            (root / "linked").symlink_to(external, target_is_directory=True)
            self.assertEqual(scan_pdk("test", root)["resource_count"], 0)

    def test_pdk_list_is_compact_but_inspect_retains_full_inventory(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "typical.lib").write_text(LIBERTY, encoding="utf-8")
            store = StudioStore(root / "studio.sqlite")
            inventory = scan_pdk("test-pdk", root)
            registered = store.register_pdk("test-pdk", inventory["root"], inventory)
            listed = store.list_pdks()
            inspected = store.get_pdk(registered["pdk_id"])

        self.assertEqual(registered["resource_count"], 1)
        self.assertNotIn("resources", registered)
        self.assertNotIn("resources", listed[0])
        self.assertEqual(len(inspected["resources"]), 1)


class ConstraintTests(unittest.TestCase):
    def test_reports_missing_clock_and_rejects_unsupported_sdc(self):
        result = validate_constraints(
            ConstraintSpec(clock_period_ns=2.5, clock_uncertainty_ns=0.1)
        )
        self.assertFalse(result["valid"])
        self.assertIn("clock_port", result["missing_information"])
        self.assertIn("clock_uncertainty_ns", result["unsupported_constraints"])

    def test_generates_only_the_supported_global_subset(self):
        result = validate_constraints(
            ConstraintSpec(
                clock_port="clk",
                clock_period_ns=2.5,
                input_transition_ps=40,
                output_load_ff=3,
            )
        )
        self.assertTrue(result["valid"])
        self.assertTrue(result["complete_for_timing"])
        self.assertIn("create_clock -period 2.5ns [get_ports clk]", result["generated_sdc"])
        self.assertNotIn("set_clock_uncertainty", result["generated_sdc"])


class StudioStoreTests(unittest.TestCase):
    def test_project_constraint_updates_are_audited(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            rtl = root / "design.v"
            rtl.write_text("module top; endmodule\n", encoding="utf-8")
            store = StudioStore(root / "studio.sqlite")
            project = store.create_project(
                {
                    "name": "unit-test",
                    "project_directory": str(root),
                    "rtl_files": [str(rtl)],
                    "top_module": "top",
                    "constraints": {},
                }
            )
            updated = store.update_project_constraints(
                project["project_id"],
                {"clock_port": "clk", "clock_period_ns": 10},
            )
            self.assertEqual(updated["constraints"]["clock_period_ns"], 10)
            events = store.events("project", project["project_id"])
            self.assertEqual(events[-1]["event_type"], "constraints_updated")

    def test_running_managed_process_is_terminated_on_cancel(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = StudioStore(root / "studio.sqlite")
            project = store.create_project(
                {
                    "name": "cancel-test",
                    "project_directory": str(root),
                    "rtl_files": [str(root / "rtl.v")],
                    "top_module": "top",
                }
            )
            plan = store.create_plan(project["project_id"], {"status": "ready"})
            job = store.create_job(
                plan["plan_id"], project["project_id"], str(root / "job.log"), str(root / "report.json")
            )
            store.update_job(job["job_id"], "running", "running")
            manager = JobManager(store, root / "workspace", root / "experiments.sqlite")
            process = subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                start_new_session=True,
            )
            manager._processes[job["job_id"]] = process
            try:
                cancelled = manager.cancel(job["job_id"])
                self.assertEqual(cancelled["status"], "cancelled")
                self.assertIsNotNone(process.poll())
            finally:
                manager.close()

    def test_job_command_passes_every_rtl_source(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manager = JobManager(
                StudioStore(root / "studio.sqlite"),
                root / "workspace",
                root / "experiments.sqlite",
            )
            plan = {
                "plan": {
                    "configuration": {
                        "mapping_liberties": [str(root / "cells.lib")],
                        "timing_liberty": str(root / "timing.lib"),
                        "backends": ["xabc"],
                        "objective": "balanced",
                        "max_experiments": 4,
                        "max_parallel_jobs": 1,
                        "workers": 4,
                        "timeout_seconds": 3600,
                        "frontend": "verilog",
                    }
                }
            }
            project = {
                "project_id": "project-id",
                "top_module": "selected_top",
                "rtl_files": [str(root / "top.v"), str(root / "child.sv")],
            }
            try:
                command = manager._command(
                    "job-id", plan, project, root / "report.json", root / "workspace"
                )
            finally:
                manager.close()
        rtl_values = [
            command[index + 1]
            for index, value in enumerate(command[:-1])
            if value == "--rtl"
        ]
        self.assertEqual(rtl_values, project["rtl_files"])


class StudioAPITests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.project_root = self.root / "project"
        self.project_root.mkdir()
        self.rtl = self.project_root / "top.v"
        self.rtl.write_text("module top(input clk, input a, output y); assign y = a; endmodule\n", encoding="utf-8")
        self.pdk_root = self.root / "pdk"
        (self.pdk_root / "lib").mkdir(parents=True)
        self.liberty = self.pdk_root / "lib" / "typical.lib"
        self.liberty.write_text(LIBERTY, encoding="utf-8")
        self.app = create_app(
            self.root / "studio.sqlite",
            self.root / "workspace",
            self.root / "experiments.sqlite",
            enforce_loopback=False,
        )
        self.client_context = TestClient(self.app)
        self.client = self.client_context.__enter__()

    def tearDown(self):
        self.client_context.__exit__(None, None, None)
        self.temporary.cleanup()

    def _project(self, constraints=None):
        response = self.client.post(
            "/api/projects",
            json={
                "name": "alu-test",
                "project_directory": str(self.project_root),
                "rtl_files": [str(self.rtl)],
                "top_module": "top",
                "pdk_id": self.pdk_id,
                "constraints": constraints or {},
            },
        )
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_local_ui_and_openapi_are_served(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        schema = self.client.get("/openapi.json").json()
        self.assertIn("/api/flows/{plan_id}/execute", schema["paths"])

    def test_pdk_scan_returns_summary_and_inspect_returns_inventory(self):
        scan = self.client.post(
            "/api/pdks/scan", json={"name": "pdk", "root": str(self.pdk_root)}
        )
        self.assertEqual(scan.status_code, 201, scan.text)
        self.assertNotIn("resources", scan.json())
        listed = self.client.get("/api/pdks")
        self.assertEqual(listed.status_code, 200)
        self.assertNotIn("resources", listed.json()[0])
        detail = self.client.get(f'/api/pdks/{scan.json()["pdk_id"]}')
        self.assertEqual(detail.status_code, 200)
        self.assertGreater(len(detail.json()["resources"]), 0)

    def test_local_only_host_guard(self):
        guarded = create_app(
            self.root / "guarded.sqlite",
            self.root / "guarded-workspace",
            self.root / "guarded-experiments.sqlite",
        )
        with TestClient(guarded) as client:
            response = client.get("/", headers={"host": "untrusted.example"})
        self.assertEqual(response.status_code, 403)

    def test_project_registration_rejects_sources_outside_root(self):
        outside = self.root / "outside.v"
        outside.write_text("module top; endmodule\n", encoding="utf-8")
        response = self.client.post(
            "/api/projects",
            json={
                "name": "unsafe",
                "project_directory": str(self.project_root),
                "rtl_files": [str(outside)],
                "top_module": "top",
            },
        )
        self.assertEqual(response.status_code, 422)

    def test_project_registration_expands_rtl_globs_relative_to_project(self):
        source_dir = self.project_root / "src"
        source_dir.mkdir()
        top = source_dir / "top.sv"
        leaf = source_dir / "leaf.v"
        top.write_text(
            "module selected_top(input a, output y); leaf u0(a, y); endmodule\n",
            encoding="utf-8",
        )
        leaf.write_text(
            "module leaf(input a, output y); assign y = ~a; endmodule\n",
            encoding="utf-8",
        )
        response = self.client.post(
            "/api/projects",
            json={
                "name": "rtl-glob",
                "project_directory": str(self.project_root),
                "rtl_files": ["src/*.sv", "src/*.v"],
                "top_module": "selected_top",
            },
        )
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(
            response.json()["rtl_files"],
            [str(top.resolve()), str(leaf.resolve())],
        )
        self.assertEqual(response.json()["top_module"], "selected_top")

    def test_project_registration_reports_unmatched_rtl_glob(self):
        response = self.client.post(
            "/api/projects",
            json={
                "name": "unmatched-glob",
                "project_directory": str(self.project_root),
                "rtl_files": ["src/*.sv"],
                "top_module": "top",
            },
        )
        self.assertEqual(response.status_code, 422)
        self.assertIn("pattern matched no files", response.json()["detail"])

    def test_multiple_rtl_sources_and_selected_top_module(self):
        wrapper = self.project_root / "wrapper.v"
        child = self.project_root / "child.sv"
        wrapper.write_text(
            "module selected_top(input a, output y); child u0(a, y); endmodule\n",
            encoding="utf-8",
        )
        child.write_text(
            "module child(input a, output y); assign y = ~a; endmodule\n",
            encoding="utf-8",
        )
        response = self.client.post(
            "/api/projects",
            json={
                "name": "multi-source",
                "project_directory": str(self.project_root),
                "rtl_files": [str(wrapper), str(child)],
                "top_module": "selected_top",
            },
        )
        self.assertEqual(response.status_code, 201, response.text)
        project = response.json()
        self.assertEqual(project["top_module"], "selected_top")
        self.assertEqual(project["rtl_files"], [str(wrapper.resolve()), str(child.resolve())])

        analysis = self.client.post(
            "/api/architecture/analyze",
            json={"project_id": project["project_id"], "frontend": "verilog"},
        )
        self.assertEqual(analysis.status_code, 200, analysis.text)
        self.assertEqual(analysis.json()["top_module"], "selected_top")
        self.assertIn(
            {"parent": "selected_top", "child": "child"},
            analysis.json()["hierarchy_edges"],
        )

        plan = self.client.post(
            "/api/flows/plan",
            json={
                "project_id": project["project_id"],
                "mapping_liberties": [str(self.liberty)],
                "timing_liberty": str(self.liberty),
                "backends": ["xabc"],
                "objective": "area",
                "frontend": "verilog",
            },
        )
        self.assertEqual(plan.status_code, 201, plan.text)
        self.assertEqual(plan.json()["project_id"], project["project_id"])

    def test_flow_plan_expands_mapping_glob_and_resolves_timing_glob(self):
        extra_liberty = self.pdk_root / "lib" / "alternate.lib"
        extra_liberty.write_text(LIBERTY.replace("studio_test", "studio_alternate"), encoding="utf-8")
        scan = self.client.post(
            "/api/pdks/scan", json={"name": "glob-pdk", "root": str(self.pdk_root)}
        )
        self.assertEqual(scan.status_code, 201, scan.text)
        self.pdk_id = scan.json()["pdk_id"]
        project = self._project({"clock_port": "clk", "clock_period_ns": 10})

        plan = self.client.post(
            "/api/flows/plan",
            json={
                "project_id": project["project_id"],
                "mapping_liberties": [str(self.liberty)],
                "timing_liberty": str(self.pdk_root / "lib" / "*.lib"),
                "backends": ["xabc"],
                "objective": "balanced",
                "frontend": "verilog",
            },
        )
        self.assertEqual(plan.status_code, 201, plan.text)
        configuration = plan.json()["plan"]["configuration"]
        self.assertEqual(configuration["mapping_liberties"], [str(self.liberty.resolve())])
        self.assertEqual(configuration["timing_liberty"], str(self.liberty.resolve()))

        mapping_plan = self.client.post(
            "/api/flows/plan",
            json={
                "project_id": project["project_id"],
                "mapping_liberties": [str(self.pdk_root / "lib" / "*.lib")],
                "timing_liberty": str(self.liberty),
                "backends": ["xabc"],
                "objective": "balanced",
                "frontend": "verilog",
            },
        )
        self.assertEqual(mapping_plan.status_code, 201, mapping_plan.text)
        self.assertEqual(
            mapping_plan.json()["plan"]["configuration"]["mapping_liberties"],
            [str(extra_liberty.resolve()), str(self.liberty.resolve())],
        )

    def test_flow_plan_reports_ambiguous_timing_glob(self):
        timing_dir = self.pdk_root / "timing"
        timing_dir.mkdir()
        (timing_dir / "slow.lib").write_text(LIBERTY, encoding="utf-8")
        (timing_dir / "fast.lib").write_text(
            LIBERTY.replace("studio_test", "studio_fast"), encoding="utf-8"
        )
        scan = self.client.post(
            "/api/pdks/scan", json={"name": "ambiguous-pdk", "root": str(self.pdk_root)}
        )
        self.assertEqual(scan.status_code, 201, scan.text)
        self.pdk_id = scan.json()["pdk_id"]
        project = self._project({"clock_port": "clk", "clock_period_ns": 10})
        response = self.client.post(
            "/api/flows/plan",
            json={
                "project_id": project["project_id"],
                "mapping_liberties": [str(self.liberty)],
                "timing_liberty": str(timing_dir / "*.lib"),
                "backends": ["xabc"],
                "objective": "balanced",
                "frontend": "verilog",
            },
        )
        self.assertEqual(response.status_code, 422)
        self.assertIn("matched multiple files", response.json()["detail"])

    def test_pdk_scan_project_creation_and_approved_job_flow(self):
        scanned = self.client.post(
            "/api/pdks/scan",
            json={"name": "test-pdk", "root": str(self.pdk_root)},
        )
        self.assertEqual(scanned.status_code, 201, scanned.text)
        self.pdk_id = scanned.json()["pdk_id"]
        project = self._project(
            {"clock_port": "clk", "clock_period_ns": 10, "input_transition_ps": 50}
        )
        plan_response = self.client.post(
            "/api/flows/plan",
            json={
                "project_id": project["project_id"],
                "mapping_liberties": [str(self.liberty)],
                "timing_liberty": str(self.liberty),
                "backends": ["xabc"],
                "objective": "balanced",
                "frontend": "verilog",
            },
        )
        self.assertEqual(plan_response.status_code, 201, plan_response.text)
        plan = plan_response.json()
        self.assertEqual(plan["plan"]["status"], "ready")
        rejected = self.client.post(f'/api/flows/{plan["plan_id"]}/execute')
        self.assertEqual(rejected.status_code, 409)
        approved = self.client.post(f'/api/flows/{plan["plan_id"]}/approve')
        self.assertEqual(approved.status_code, 200)
        with mock.patch.object(
            self.app.state.jobs,
            "submit",
            return_value={"job_id": "JOB-test", "status": "queued"},
        ):
            launched = self.client.post(f'/api/flows/{plan["plan_id"]}/execute')
        self.assertEqual(launched.status_code, 202)

    def test_constraints_api_persists_supported_configuration(self):
        scan = self.client.post("/api/pdks/scan", json={"name": "pdk", "root": str(self.pdk_root)})
        self.pdk_id = scan.json()["pdk_id"]
        project = self._project()
        result = self.client.put(
            f'/api/projects/{project["project_id"]}/constraints',
            json={"constraints": {"clock_port": "clk", "clock_period_ns": 4}},
        )
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["constraints"]["clock_period_ns"], 4)


class ArchitectureAnalyzerTests(unittest.TestCase):
    def test_yosys_extraction_reports_ports_and_hierarchy(self):
        from orchestration.flow_manager import tool_config

        if not tool_config.resolve_tool("yosys"):
            self.skipTest("Yosys is unavailable")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            rtl = root / "design.v"
            rtl.write_text(
                "module child(input a, output y); assign y = ~a; endmodule\n"
                "module top(input clk, input a, output y); child u0(a,y); endmodule\n",
                encoding="utf-8",
            )
            result = analyze_rtl([rtl], "top", "verilog", output_root=root / "analysis")
        self.assertEqual(result["status"], "analyzed")
        self.assertIn({"parent": "top", "child": "child"}, result["hierarchy_edges"])
        self.assertEqual(
            {port["name"] for port in result["top_level_ports"]},
            {"clk", "a", "y"},
        )
        self.assertTrue(
            any(
                "clk" in module["clock_reset_name_candidates"]
                for module in result["modules"]
            )
        )


if __name__ == "__main__":
    unittest.main()
