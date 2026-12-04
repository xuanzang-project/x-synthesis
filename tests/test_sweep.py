import csv
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "orchestration/flow_manager"))
import flow


class LibertySweepTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="xuanzang-sweep-")
        self.out = Path(self.temp.name)
        self.rtl = self.out / "design.v"
        self.timing_liberty = self.out / "timing.lib"
        self.mapping_liberties = [
            self.out / "fast.lib",
            self.out / "small.lib",
        ]
        self.rtl.write_text("module design; endmodule\n", encoding="utf-8")
        self.timing_liberty.write_text("timing library\n", encoding="utf-8")
        for path in self.mapping_liberties:
            path.write_text(f"mapping library {path.stem}\n", encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    @staticmethod
    def _flow_report(map_liberty):
        return {
            "design": "design",
            "mapping_backend": "xabc",
            "synthesis_runtime_seconds": 1.25,
            "liberty": {
                "mapping": str(map_liberty),
                "mapping_sha256": f"hash-{map_liberty.stem}",
                "mapping_library_name": map_liberty.stem,
                "timing": "/tmp/timing.lib",
            },
            "synthesis_statistics": {
                "mapped_cell_count": 5,
                "cell_area": 12.5,
                "cell_count_by_type": {"AND2": 2, "INV": 3},
            },
            "timing": {
                "analysis_kind": "pre-layout_estimate",
                "critical_path_delay_s": 1.0e-9,
                "worst_setup_slack_s": 2.0e-9,
                "setup_violations": None,
                "hold_violations": None,
                "power_estimate_w": None,
            },
            "runtime_seconds": {
                "mapping": 0.5,
                "timing": 0.25,
                "total": 2.0,
            },
        }

    def test_sweep_writes_one_complete_csv_row_per_mapping_library(self):
        def fake_run_flow(**kwargs):
            return self._flow_report(kwargs["map_liberty"])

        with mock.patch.object(flow, "run_flow", side_effect=fake_run_flow) as run:
            result = flow.run_sweep(
                rtl=self.rtl,
                top="design",
                map_liberties=self.mapping_liberties,
                timing_liberty=self.timing_liberty,
                backend="xabc",
                out=self.out / "sweep",
                workers=4,
                frontend="verilog",
            )

        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["library_count"], 2)
        self.assertEqual(result["result_count"], 2)
        self.assertEqual([call.kwargs["workers"] for call in run.call_args_list], [4, 4])
        self.assertEqual(
            len({call.kwargs["out"] for call in run.call_args_list}),
            2,
        )
        with Path(result["csv_output"]).open(encoding="utf-8", newline="") as source:
            rows = list(csv.DictReader(source))
        self.assertEqual([row["mapping_library_name"] for row in rows], ["fast", "small"])
        self.assertTrue(all(row["status"] == "passed" for row in rows))
        self.assertTrue(all(row["mapped_cell_count"] == "5" for row in rows))
        self.assertEqual(
            rows[0]["cell_count_by_type"],
            '{"AND2":2,"INV":3}',
        )
        self.assertEqual(rows[0]["critical_path_delay_s"], "1e-09")

    def test_sweep_records_failures_and_continues(self):
        def fake_run_flow(**kwargs):
            if kwargs["map_liberty"] == self.mapping_liberties[1]:
                raise RuntimeError("mapping failed")
            return self._flow_report(kwargs["map_liberty"])

        with mock.patch.object(flow, "run_flow", side_effect=fake_run_flow) as run:
            result = flow.run_sweep(
                rtl=self.rtl,
                top="design",
                map_liberties=self.mapping_liberties,
                timing_liberty=self.timing_liberty,
                backend="xabc",
                out=self.out / "failed-sweep",
                workers=4,
                frontend="verilog",
            )

        self.assertEqual(result["status"], "failed")
        self.assertEqual(run.call_count, 2)
        with Path(result["csv_output"]).open(encoding="utf-8", newline="") as source:
            rows = list(csv.DictReader(source))
        self.assertEqual([row["status"] for row in rows], ["passed", "failed"])
        self.assertIn("mapping failed", rows[1]["error"])

    def test_sweep_cli_defaults_to_four_workers(self):
        argv_patch = mock.patch.object(
            sys,
            "argv",
            [
                "flow.py",
                "sweep",
                "--rtl",
                str(self.rtl),
                "--top",
                "design",
                "--map-liberty",
                str(self.mapping_liberties[0]),
                "--liberty",
                str(self.timing_liberty),
                "--out",
                str(self.out / "cli-sweep"),
            ],
        )
        run_patch = mock.patch.object(
            flow,
            "run_sweep",
            return_value={"status": "passed", "library_count": 1, "result_count": 1},
        )
        with argv_patch:
            with run_patch as run:
                self.assertEqual(flow.main(), 0)
        self.assertEqual(run.call_args.kwargs["workers"], 4)


if __name__ == "__main__":
    unittest.main()
