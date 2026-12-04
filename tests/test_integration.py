import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FLOW_MANAGER = ROOT / "orchestration/flow_manager"
sys.path.insert(0, str(FLOW_MANAGER))
import flow
import tool_config
import verify
sys.path.insert(0, str(ROOT / "orchestration/corner_manager"))
import manager


class IntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not tool_config.resolve_tool("yosys"):
            raise unittest.SkipTest("Yosys is unavailable")
        cls.temp = tempfile.TemporaryDirectory(prefix="xuanzang-tests-")
        cls.out = Path(cls.temp.name)
        cls.rtl = ROOT / "examples/alu8.v"
        cls.map_lib = ROOT / "synthesis/yosys/tests/abc_new/openroad/cm_test_cells.lib"
        cls.timing_lib = cls.out / "minimal_timing.lib"
        subprocess.run(
            [
                sys.executable,
                str(ROOT / "tests/fixtures/generate_minimal_liberty.py"),
                "--output",
                str(cls.timing_lib),
            ],
            cwd=ROOT,
            check=True,
        )
        cls.xabc_report = None
        cls.compare_report = None

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "temp"):
            cls.temp.cleanup()

    def test_rtl_parsing(self):
        yosys = tool_config.resolve_tool("yosys")
        result = subprocess.run(
            [
                yosys,
                "-Q",
                "-p",
                f'read_verilog "{self.rtl}"; hierarchy -check -top alu8',
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_systemverilog_frontend(self):
        yosys = tool_config.resolve_tool("yosys")
        command = (
            "plugin -i slang; "
            f"read_slang {self.rtl} --top alu8; "
            "hierarchy -check -top alu8"
        )
        result = subprocess.run(
            [yosys, "-Q", "-p", command],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Executing SLANG frontend", result.stdout + result.stderr)

    def test_yosys_synthesis(self):
        yosys = tool_config.resolve_tool("yosys")
        result = subprocess.run(
            [
                yosys,
                "-Q",
                "-p",
                f'read_verilog "{self.rtl}"; hierarchy -top alu8; synth -top alu8 -noabc',
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Printing statistics", result.stdout + result.stderr)

    def test_xabc_mapping(self):
        if not tool_config.resolve_tool("xabc"):
            self.skipTest("XABC is unavailable")
        self.__class__.xabc_report = flow.run_flow(
            self.rtl,
            "alu8",
            self.map_lib,
            self.timing_lib,
            "xabc",
            self.out / "xabc-flow",
            2,
            "slang",
            clock_period="10ns",
        )
        self.assertGreater(
            self.xabc_report["synthesis_statistics"]["mapped_cell_count"], 0
        )

    def test_xsta_timing(self):
        if self.xabc_report is None:
            self.skipTest("XABC flow did not run")
        timing = self.xabc_report["timing"]
        self.assertEqual(timing["analysis_kind"], "pre-layout_estimate")
        self.assertGreater(timing["critical_path_delay_s"], 0)
        self.assertTrue(Path(self.xabc_report["artifacts"]["timing_report"]).is_file())

    def test_verilator_lint(self):
        if not tool_config.resolve_tool("verilator"):
            self.skipTest("Verilator is unavailable")
        result = verify.run_lint(self.rtl, "alu8", self.out / "lint")
        self.assertEqual(result["status"], "passed")

    def test_verilator_simulation(self):
        if not tool_config.resolve_tool("verilator"):
            self.skipTest("Verilator is unavailable")
        result = verify.run_simulation(
            self.rtl,
            ROOT / "examples/alu8_tb.sv",
            "alu8_tb",
            self.out / "simulation",
        )
        self.assertEqual(result["status"], "passed")
        self.assertIn(
            "alu8 simulation passed",
            Path(result["simulation_log"]).read_text(encoding="utf-8"),
        )

    def test_symbiyosys_formal(self):
        if not tool_config.resolve_tool("sby"):
            self.skipTest("SymbiYosys is unavailable")
        result = verify.run_formal(
            ROOT / "tests/fixtures/alu8.sby", self.out / "formal"
        )
        self.assertEqual(result["status"], "passed")
        self.assertIn("PASS", Path(result["log"]).read_text(encoding="utf-8"))

    def test_end_to_end_comparison(self):
        if not tool_config.resolve_tool("xabc"):
            self.skipTest("XABC is unavailable")
        self.__class__.compare_report = flow.run_flow(
            self.rtl,
            "alu8",
            self.map_lib,
            self.timing_lib,
            "compare",
            self.out / "compare-flow",
            1,
            "slang",
            clock_period="10ns",
        )
        self.assertEqual(
            set(self.compare_report["comparison"]), {"stock-abc", "xabc"}
        )
        premap_paths = {
            entry["artifacts"]["premap_blif"]
            for entry in self.compare_report["comparison"].values()
        }
        self.assertEqual(len(premap_paths), 1)
        self.assertTrue(
            (self.out / "compare-flow/report.json").is_file()
        )

    def test_mmmc_uses_one_mapped_netlist_for_all_views(self):
        if not tool_config.resolve_tool("xabc"):
            self.skipTest("XABC is unavailable")
        base_liberty = self.timing_lib.read_text(encoding="utf-8")
        labels = (("ss", 125.0), ("tt", 25.0), ("ff", -40.0))
        config = {
            "schema_version": 1,
            "max_workers": 2,
            "mapping_workers": 1,
            "mapping": {"corner": "tt", "backend": "xabc"},
            "corners": {},
            "modes": {
                "functional": {"sdc": "functional.sdc"},
                "test": {"sdc": "test.sdc"},
            },
            "scenarios": [],
        }
        for label, temperature in labels:
            liberty = self.out / f"{label}.lib"
            liberty.write_text(
                base_liberty.replace(
                    "temperature : 25.0", f"temperature : {temperature}"
                ),
                encoding="utf-8",
            )
            config["corners"][label] = {
                "process": 1.0,
                "voltage": 1.0,
                "temperature": temperature,
                "liberty": str(liberty),
                "mapping_liberty": str(self.map_lib),
            }
            for mode in ("functional", "test"):
                config["scenarios"].append(
                    {"id": f"{mode}_{label}", "mode": mode, "corner": label}
                )
        (self.out / "functional.sdc").write_text(
            "create_clock -period 10ns [get_ports clk]\n"
            "set_input_transition 50ps [all_inputs]\n"
            "set_load 2fF [all_outputs]\n",
            encoding="utf-8",
        )
        (self.out / "test.sdc").write_text(
            "create_clock -period 8ns [get_ports clk]\n"
            "set_input_transition 40ps [all_inputs]\n"
            "set_load 3fF [all_outputs]\n",
            encoding="utf-8",
        )
        config_path = self.out / "scenarios.json"
        config_path.write_text(json.dumps(config), encoding="utf-8")
        report = manager.run_manager(
            config_path,
            self.rtl,
            "alu8",
            self.out / "mmmc-common-only",
            "slang",
        )
        self.assertEqual(report["status"], "passed")
        self.assertEqual(report["execution_mode"], "single_common_mapped_netlist")
        self.assertEqual(report["mapping"]["corner"], "tt")
        self.assertEqual(report["mapping"]["backend"], "xabc")
        self.assertEqual(len(report["scenarios"]), 6)
        netlists = {item["result"]["mapped_netlist"] for item in report["scenarios"]}
        hashes = {item["result"]["mapped_netlist_sha256"] for item in report["scenarios"]}
        synthesis_logs = {
            item["result"]["artifacts"]["mapping_artifacts"]["synthesis_log"]
            for item in report["scenarios"]
        }
        self.assertEqual(len(netlists), 1)
        self.assertEqual(len(hashes), 1)
        self.assertEqual(len(synthesis_logs), 1)

    def test_unsupported_sdc_is_rejected(self):
        path = self.out / "unsupported.sdc"
        path.write_text(
            "set_false_path -from [all_inputs] -to [all_outputs]\n",
            encoding="utf-8",
        )
        with self.assertRaisesRegex(ValueError, "unsupported SDC command"):
            manager._load_sdc(path)


if __name__ == "__main__":
    unittest.main()
