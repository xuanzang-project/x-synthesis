#!/usr/bin/env python3
"""Run Verilator lint/simulation and SymbiYosys formal checks."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

import tool_config

ROOT = Path(__file__).resolve().parents[2]


def _resolve(value: str | Path) -> Path:
    path = Path(value).expanduser()
    return path.resolve() if path.is_absolute() else (ROOT / path).resolve()


def _execute(command: list[str], cwd: Path, log: Path) -> tuple[float, int, str]:
    log.parent.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()
    with log.open("w", encoding="utf-8") as output:
        result = subprocess.run(
            command, cwd=cwd, stdout=output, stderr=subprocess.STDOUT, text=True, check=False
        )
    elapsed = time.monotonic() - start
    content = log.read_text(encoding="utf-8", errors="replace")
    if result.returncode:
        raise RuntimeError(
            f"Command failed with status {result.returncode}: {' '.join(command)}\n"
            f"Log: {log}\n" + "\n".join(content.splitlines()[-25:])
        )
    return elapsed, result.returncode, content


def run_lint(rtl: Path, top: str, out: Path) -> dict:
    verilator = tool_config.resolve_tool("verilator")
    if not verilator:
        raise RuntimeError("Verilator not found; set VERILATOR or XUANZANG_VERILATOR.")
    elapsed, _, _ = _execute(
        [verilator, "--lint-only", "--top-module", top, str(rtl)],
        ROOT,
        out / "verilator-lint.log",
    )
    return {"status": "passed", "runtime_seconds": elapsed, "log": str(out / "verilator-lint.log")}


def run_simulation(rtl: Path, testbench: Path, top: str, out: Path) -> dict:
    verilator = tool_config.resolve_tool("verilator")
    if not verilator:
        raise RuntimeError("Verilator not found; set VERILATOR or XUANZANG_VERILATOR.")
    object_dir = out / "obj_dir"
    elapsed, _, _ = _execute(
        [
            verilator,
            "--binary",
            "--timing",
            "--top-module",
            top,
            "--Mdir",
            str(object_dir),
            str(rtl),
            str(testbench),
        ],
        ROOT,
        out / "verilator-build.log",
    )
    executable = object_dir / f"V{top}"
    if not executable.is_file():
        raise RuntimeError(f"Verilator did not produce the simulation executable: {executable}")
    run_elapsed, _, output = _execute([str(executable)], ROOT, out / "simulation.log")
    if "$fatal" in output or "failed" in output.lower():
        raise RuntimeError(f"Simulation reported a failure; see {out / 'simulation.log'}")
    return {
        "status": "passed",
        "runtime_seconds": elapsed + run_elapsed,
        "build_log": str(out / "verilator-build.log"),
        "simulation_log": str(out / "simulation.log"),
    }


def run_formal(config: Path, out: Path) -> dict:
    sby = tool_config.resolve_tool("sby")
    if not sby:
        raise RuntimeError("SymbiYosys not found; set SBY or XUANZANG_SBY.")
    command = tool_config.command_for("sby", sby) + [
        "-f",
        "-d",
        str(out / "sby"),
        str(config),
    ]
    elapsed, _, output = _execute(command, ROOT, out / "sby.log")
    if "PASS" not in output:
        raise RuntimeError(f"SBY exited successfully but did not report PASS; see {out / 'sby.log'}")
    return {"status": "passed", "runtime_seconds": elapsed, "log": str(out / "sby.log")}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("lint", "simulate", "formal", "all"))
    parser.add_argument("--rtl", type=_resolve, default=ROOT / "examples/alu8.v")
    parser.add_argument("--testbench", type=_resolve, default=ROOT / "examples/alu8_tb.sv")
    parser.add_argument("--top", default="alu8")
    parser.add_argument("--testbench-top", default="alu8_tb")
    parser.add_argument("--formal-config", type=_resolve, default=ROOT / "tests/fixtures/alu8.sby")
    parser.add_argument("--out", type=_resolve, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    results = {}
    try:
        if args.action in {"lint", "all"}:
            results["lint"] = run_lint(args.rtl, args.top, args.out)
        if args.action in {"simulate", "all"}:
            results["simulation"] = run_simulation(
                args.rtl, args.testbench, args.testbench_top, args.out
            )
        if args.action in {"formal", "all"}:
            results["formal"] = run_formal(args.formal_config, args.out)
    except (OSError, RuntimeError) as error:
        report = {"verification": results, "status": "failed", "error": str(error)}
        (args.out / "verification.json").write_text(
            json.dumps(report, indent=2) + "\n", encoding="utf-8"
        )
        print(f"Verification failed: {error}", file=sys.stderr)
        return 1
    report = {
        "design": args.top,
        "status": "passed",
        "verification": results,
        "tool_versions": tool_config.discover(),
    }
    (args.out / "verification.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
