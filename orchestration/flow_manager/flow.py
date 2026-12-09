#!/usr/bin/env python3
"""Run independent synthesis, mapping, and pre-layout timing analysis."""

from __future__ import annotations

import argparse
import concurrent.futures
import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

from liberty import load_liberty, validate_cell_compatibility
import tool_config

ROOT = Path(__file__).resolve().parents[2]
SWEEP_CSV_FIELDS = (
    "library_index",
    "design",
    "requested_backend",
    "mapping_backend",
    "mapping_liberty",
    "mapping_library_name",
    "mapping_liberty_sha256",
    "timing_liberty",
    "status",
    "xabc_workers",
    "mapped_cell_count",
    "cell_area",
    "cell_count_by_type",
    "analysis_kind",
    "critical_path_delay_s",
    "worst_setup_slack_s",
    "setup_violations",
    "hold_violations",
    "power_estimate_w",
    "synthesis_runtime_seconds",
    "mapping_runtime_seconds",
    "timing_runtime_seconds",
    "total_runtime_seconds",
    "report_json",
    "error",
)


def _resolve_path(value: str | Path) -> Path:
    path = Path(value).expanduser()
    return path.resolve() if path.is_absolute() else (ROOT / path).resolve()


def _quoted(path: Path | str) -> str:
    return '"' + str(path).replace("\\", "\\\\").replace('"', '\\"') + '"'


def normalize_rtl_sources(
    rtl: Path | str | list[Path | str] | tuple[Path | str, ...],
) -> list[Path]:
    configured = rtl if isinstance(rtl, (list, tuple)) else [rtl]
    sources = [Path(source).expanduser().resolve() for source in configured]
    if not sources:
        raise ValueError("At least one RTL source file is required")
    if len(set(sources)) != len(sources):
        raise ValueError("RTL source files must not contain duplicates")
    return sources


def rtl_read_commands(sources: list[Path], top: str, frontend: str) -> str:
    if frontend == "slang":
        plugin = os.environ.get("YOSYS_SLANG_PLUGIN")
        slang_plugin = str(Path(plugin).resolve()) if plugin else "slang"
        if any(character.isspace() for character in slang_plugin) or any(
            character.isspace() for source in sources for character in str(source)
        ):
            raise ValueError("Yosys-Slang does not accept quoted paths; use paths without whitespace.")
        return (
            f"plugin -i {slang_plugin}; "
            f"read_slang {' '.join(map(str, sources))} --top {top}; "
        )
    if frontend == "verilog":
        return "".join(
            f"read_verilog {'-sv ' if source.suffix.lower() == '.sv' else ''}"
            f"{_quoted(source)}; "
            for source in sources
        )
    raise ValueError(f"Unknown RTL frontend: {frontend}")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _tail(path: Path, limit: int = 20) -> str:
    try:
        return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:])
    except OSError:
        return "(log unavailable)"


def _run_logged(
    command: list[str], cwd: Path, log: Path, timeout_seconds: int = 3600
) -> float:
    log.parent.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()
    with log.open("w", encoding="utf-8") as output:
        try:
            result = subprocess.run(
                command,
                cwd=cwd,
                stdout=output,
                stderr=subprocess.STDOUT,
                text=True,
                check=False,
                timeout=timeout_seconds,
            )
        except subprocess.TimeoutExpired as error:
            raise RuntimeError(
                f"Command exceeded timeout of {timeout_seconds} seconds: "
                f"{' '.join(command)}\nLog: {log}"
            ) from error
    elapsed = time.monotonic() - start
    if result.returncode:
        raise RuntimeError(
            f"Command failed with status {result.returncode}: {' '.join(command)}\n"
            f"Log: {log}\n{_tail(log)}"
        )
    return elapsed


def _yosys_script(script: str, log: Path, timeout_seconds: int = 3600) -> float:
    yosys = tool_config.resolve_tool("yosys")
    if not yosys:
        raise RuntimeError("Yosys not found; set YOSYS or XUANZANG_YOSYS.")
    return _run_logged([yosys, "-Q", "-p", script], ROOT, log, timeout_seconds)


def _cell_data(netlist: Path, top: str) -> tuple[dict[str, int], dict]:
    data = json.loads(netlist.read_text(encoding="utf-8"))
    module = data.get("modules", {}).get(top)
    if module is None:
        raise ValueError(f"Mapped netlist {netlist} does not contain top module {top!r}")
    counts = Counter(cell["type"] for cell in module.get("cells", {}).values())
    return dict(sorted(counts.items())), data


def _run_timing(
    netlist: Path,
    liberty: Path,
    out: Path,
    clock_period: str | None,
    input_slew: str | None,
    output_load: str | None,
    timeout_seconds: int = 3600,
) -> tuple[dict, float, Path]:
    xsta = tool_config.resolve_tool("xsta")
    if not xsta:
        raise RuntimeError("XSTA not found; set XSTA or XUANZANG_XSTA.")
    report_path = out / "timing.txt"
    command = [
        xsta,
        "--netlist",
        str(netlist),
        "--liberty",
        str(liberty),
        "--report",
        str(report_path),
    ]
    for option, value in (
        ("--clock-period", clock_period),
        ("--input-slew", input_slew),
        ("--output-load", output_load),
    ):
        if value is not None:
            command.extend([option, value])
    try:
        elapsed = _run_logged(command, out, out / "xsta.log", timeout_seconds)
    except RuntimeError:
        if not report_path.is_file():
            raise
        report_text = report_path.read_text(encoding="utf-8", errors="replace")
        if "No reachable timing endpoints were found." not in report_text:
            raise
        elapsed = 0.0
    if not report_path.is_file():
        raise RuntimeError(f"XSTA completed without writing its report: {report_path}")
    report = report_path.read_text(encoding="utf-8", errors="replace")
    arrival = re.search(r"Data arrival:\s*([-+]?\d+(?:\.\d+)?)\s*ps", report)
    slack = re.search(r"Setup slack:\s*([-+]?\d+(?:\.\d+)?)\s*ps", report)
    result = {
        "analysis_kind": "pre-layout_estimate",
        "critical_path_delay_s": float(arrival.group(1)) * 1e-12 if arrival else None,
        "worst_setup_slack_s": float(slack.group(1)) * 1e-12 if slack else None,
        "setup_violations": None,
        "hold_violations": None,
        "power_estimate_w": None,
        "unsupported_metrics": [
            "XSTA v0.1 flow does not report summarized setup/hold violation counts or power."
        ],
        "clock_period": clock_period,
        "input_slew": input_slew,
        "output_load": output_load,
    }
    return result, elapsed, report_path


def _map_backend(
    backend: str,
    premap: Path,
    top: str,
    map_liberty: Path,
    timing_liberty: Path,
    out: Path,
    workers: int,
    timing_options: tuple[str | None, str | None, str | None],
    pdk: str | None,
    analyze_timing: bool = True,
    timeout_seconds: int = 3600,
) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    local_map_lib = out / "mapping.lib"
    shutil.copy2(map_liberty, local_map_lib)
    mapped_blif = out / "mapped.blif"
    mapped_json = out / "mapped.json"
    stats_json = out / "mapped_stats.json"

    start = time.monotonic()
    if backend == "xabc":
        xabc = tool_config.resolve_tool("xabc")
        if not xabc:
            raise RuntimeError("XABC not found; set XABC or XUANZANG_XABC.")
        script = (
            f"read_blif {_quoted(premap)}; "
            f"read_lib {_quoted(local_map_lib)}; "
            "strash; map; "
            f"write_blif {_quoted(mapped_blif)}"
        )
        map_elapsed = _run_logged(
            [xabc, "-s", "-j", str(workers), "-c", script],
            out,
            out / "xabc.log",
            timeout_seconds,
        )
        if not mapped_blif.is_file() or mapped_blif.stat().st_size == 0:
            raise RuntimeError(f"XABC completed without a mapped BLIF: {mapped_blif}")
        import_script = (
            f"read_liberty -lib {_quoted(timing_liberty)}; "
            f"read_blif {_quoted(mapped_blif)}; "
            f"hierarchy -check -top {top}; "
            f"dfflibmap -liberty {_quoted(local_map_lib)}; "
            "opt; "
            f"tee -o {_quoted(stats_json)} stat -json -liberty {_quoted(timing_liberty)}; "
            f"write_json {_quoted(mapped_json)}"
        )
        import_elapsed = _yosys_script(import_script, out / "import.log", timeout_seconds)
    elif backend == "stock-abc":
        yosys_script = (
            f"read_liberty -lib {_quoted(timing_liberty)}; "
            f"read_blif {_quoted(premap)}; "
            f"hierarchy -check -top {top}; "
            "techmap; "
            f"abc -liberty {_quoted(local_map_lib)}; "
            "clean; "
            f"tee -o {_quoted(stats_json)} stat -json -liberty {_quoted(timing_liberty)}; "
            f"write_blif -top {top} {_quoted(mapped_blif)}; "
            f"write_json {_quoted(mapped_json)}"
        )
        map_elapsed = _yosys_script(yosys_script, out / "stock-abc.log", timeout_seconds)
        import_elapsed = 0.0
    else:
        raise ValueError(f"Unsupported mapping backend: {backend}")

    cell_counts, _ = _cell_data(mapped_json, top)
    used_cells = set(cell_counts)
    mapping_view = load_liberty(local_map_lib)
    timing_view = load_liberty(timing_liberty)
    validate_cell_compatibility(mapping_view, timing_view, used_cells)
    physical_cells = {
        cell: count
        for cell, count in cell_counts.items()
        if not cell.startswith("$_") and cell in timing_view.cells
    }
    if any(
        not cell.startswith("$_")
        and cell in timing_view.cells
        and timing_view.cells[cell].area is None
        for cell in used_cells
    ):
        area = None
    else:
        area = sum(
            count * float(timing_view.cells[cell].area)
            for cell, count in physical_cells.items()
            if timing_view.cells[cell].area is not None
        )
        if not physical_cells:
            area = None

    if analyze_timing:
        timing, timing_elapsed, timing_report = _run_timing(
            mapped_json,
            timing_liberty,
            out,
            *timing_options,
            timeout_seconds,
        )
    else:
        timing = {"status": "not_run"}
        timing_elapsed = 0.0
        timing_report = None
    end = time.monotonic()
    return {
        "design": top,
        "mapping_backend": backend,
        "pdk": pdk,
        "liberty": {
            "mapping": str(map_liberty),
            "mapping_sha256": _sha256(map_liberty),
            "mapping_library_name": mapping_view.name,
            "timing": str(timing_liberty),
            "timing_sha256": _sha256(timing_liberty),
            "timing_library_name": timing_view.name,
            "area_units": "Liberty area units; not physical area",
        },
        "synthesis_statistics": {
            "mapped_cell_count": sum(cell_counts.values()),
            "cell_count_by_type": cell_counts,
            "cell_area": area,
        },
        "timing": timing,
        "verification": {"status": "not_run"},
        "runtime_seconds": {
            "mapping": map_elapsed + import_elapsed,
            "timing": timing_elapsed,
            "total": end - start,
        },
        "artifacts": {
            "premap_blif": str(premap),
            "mapped_blif": str(mapped_blif),
            "mapped_netlist": str(mapped_json),
            "mapping_log": str(out / ("xabc.log" if backend == "xabc" else "stock-abc.log")),
            "mapped_stats": str(stats_json),
            **(
                {"timing_log": str(out / "xsta.log"), "timing_report": str(timing_report)}
                if timing_report
                else {}
            ),
        },
        "tool_versions": tool_config.discover(),
    }


def run_flow(
    rtl: Path | list[Path] | tuple[Path, ...],
    top: str,
    map_liberty: Path,
    timing_liberty: Path,
    backend: str,
    out: Path,
    workers: int,
    frontend: str,
    pdk: str | None = None,
    clock_period: str | None = None,
    input_slew: str | None = None,
    output_load: str | None = None,
    analyze_timing: bool = True,
    timeout_seconds: int = 3600,
) -> dict:
    sources = normalize_rtl_sources(rtl)
    for source in sources:
        if not source.is_file():
            raise FileNotFoundError(f"RTL source does not exist: {source}")
    if not map_liberty.is_file():
        raise FileNotFoundError(f"Mapping Liberty does not exist: {map_liberty}")
    if not timing_liberty.is_file():
        raise FileNotFoundError(f"Timing Liberty does not exist: {timing_liberty}")
    if workers < 1:
        raise ValueError("--workers must be at least 1")
    if timeout_seconds < 1:
        raise ValueError("--timeout-seconds must be at least 1")
    out.mkdir(parents=True, exist_ok=True)
    premap = out / "premap.blif"
    synth_stats = out / "synthesis_stats.json"
    read_rtl = rtl_read_commands(sources, top, frontend)
    synth_script = (
        f"{read_rtl}hierarchy -check -top {top}; "
        f"synth -top {top} -noabc; "
        "delete t:$print t:$write t:$finish t:$stop t:$check t:$check_xyce; "
        "opt; dfflegalize -cell $_DFF_P_ 01 -mince 1 -minsrst 1; "
        f"tee -o {_quoted(synth_stats)} stat -json; "
        f"write_blif -top {top} {_quoted(premap)}"
    )
    synth_runtime = _yosys_script(synth_script, out / "synthesis.log", timeout_seconds)
    if not premap.is_file() or premap.stat().st_size == 0:
        raise RuntimeError(f"Yosys completed without writing the pre-map BLIF: {premap}")
    timing_options = (clock_period, input_slew, output_load)
    rtl_digest = hashlib.sha256()
    for source in sources:
        rtl_digest.update(str(source).encode("utf-8"))
        rtl_digest.update(b"\0")
        with source.open("rb") as source_stream:
            for block in iter(lambda: source_stream.read(1024 * 1024), b""):
                rtl_digest.update(block)
    common = {
        "design": top,
        "rtl": str(sources[0]) if len(sources) == 1 else [str(source) for source in sources],
        "rtl_sha256": _sha256(sources[0]) if len(sources) == 1 else rtl_digest.hexdigest(),
        "frontend": frontend,
        "synthesis_runtime_seconds": synth_runtime,
        "pre_mapping_synthesis_statistics": json.loads(
            synth_stats.read_text(encoding="utf-8")
        ),
        "pdk": pdk,
    }
    if backend == "compare":
        results: dict[str, dict] = {}
        failures: list[str] = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            future_map = {
                pool.submit(
                    _map_backend,
                    name,
                    premap,
                    top,
                    map_liberty,
                    timing_liberty,
                    out / name,
                    workers,
                    timing_options,
                    pdk,
                    analyze_timing,
                    timeout_seconds,
                ): name
                for name in ("stock-abc", "xabc")
            }
            for future in concurrent.futures.as_completed(future_map):
                name = future_map[future]
                try:
                    results[name] = future.result()
                except Exception as error:
                    failures.append(f"{name}: {error}")
        report = {
            **common,
            "mapping_backend": "compare",
            "comparison": results,
            "verification": {"status": "not_run"},
            "artifacts": {"premap_blif": str(premap), "synthesis_log": str(out / "synthesis.log")},
        }
        if failures:
            report["errors"] = failures
            _write_report(out / "report.json", report)
            raise RuntimeError("One or more comparison backends failed: " + "; ".join(failures))
    else:
        result = _map_backend(
            backend,
            premap,
            top,
            map_liberty,
            timing_liberty,
            out / backend,
            workers,
            timing_options,
            pdk,
            analyze_timing,
            timeout_seconds,
        )
        report = {
            **common,
            **result,
            "artifacts": {
                **result["artifacts"],
                "synthesis_log": str(out / "synthesis.log"),
                "synthesis_stats": str(synth_stats),
            },
        }
    _write_report(out / "report.json", report)
    return report


def _sweep_report_rows(
    report: dict,
    library_index: int,
    mapping_liberty: Path,
    timing_liberty: Path,
    backend: str,
    workers: int,
    report_path: Path,
) -> list[dict]:
    if "comparison" in report:
        backend_results = sorted(report["comparison"].items())
    else:
        backend_results = [(report.get("mapping_backend", backend), report)]
    errors = report.get("errors", [])
    rows = []
    for result_backend, result in backend_results:
        liberty = result.get("liberty", {})
        statistics = result.get("synthesis_statistics", {})
        timing = result.get("timing", {})
        runtime = result.get("runtime_seconds", {})
        rows.append(
            {
                "library_index": library_index,
                "design": report.get("design", ""),
                "requested_backend": backend,
                "mapping_backend": result_backend,
                "mapping_liberty": liberty.get("mapping", str(mapping_liberty)),
                "mapping_library_name": liberty.get("mapping_library_name", ""),
                "mapping_liberty_sha256": liberty.get(
                    "mapping_sha256", ""
                ),
                "timing_liberty": liberty.get("timing", str(timing_liberty)),
                "status": "failed" if errors else "passed",
                "xabc_workers": workers,
                "mapped_cell_count": statistics.get("mapped_cell_count", ""),
                "cell_area": statistics.get("cell_area", ""),
                "cell_count_by_type": json.dumps(
                    statistics.get("cell_count_by_type", {}),
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                "analysis_kind": timing.get("analysis_kind", ""),
                "critical_path_delay_s": timing.get("critical_path_delay_s", ""),
                "worst_setup_slack_s": timing.get("worst_setup_slack_s", ""),
                "setup_violations": timing.get("setup_violations", ""),
                "hold_violations": timing.get("hold_violations", ""),
                "power_estimate_w": timing.get("power_estimate_w", ""),
                "synthesis_runtime_seconds": report.get(
                    "synthesis_runtime_seconds", ""
                ),
                "mapping_runtime_seconds": runtime.get("mapping", ""),
                "timing_runtime_seconds": runtime.get("timing", ""),
                "total_runtime_seconds": runtime.get("total", ""),
                "report_json": str(report_path),
                "error": "; ".join(str(error) for error in errors),
            }
        )
    return rows


def run_sweep(
    rtl: Path,
    top: str,
    map_liberties: list[Path],
    timing_liberty: Path,
    backend: str,
    out: Path,
    workers: int,
    frontend: str,
    csv_output: Path | None = None,
    pdk: str | None = None,
    clock_period: str | None = None,
    input_slew: str | None = None,
    output_load: str | None = None,
) -> dict:
    if not map_liberties:
        raise ValueError("At least one mapping Liberty file is required")
    if workers < 1:
        raise ValueError("--workers must be at least 1")
    out.mkdir(parents=True, exist_ok=True)
    csv_path = csv_output or out / "liberty_sweep.csv"
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for index, map_liberty in enumerate(map_liberties, start=1):
        slug = re.sub(r"[^A-Za-z0-9._-]+", "_", map_liberty.stem).strip("._-")
        run_dir = out / "runs" / f"{index:03d}-{slug or 'library'}"
        report_path = run_dir / "report.json"
        try:
            report = run_flow(
                rtl=rtl,
                top=top,
                map_liberty=map_liberty,
                timing_liberty=timing_liberty,
                backend=backend,
                out=run_dir,
                workers=workers,
                frontend=frontend,
                pdk=pdk,
                clock_period=clock_period,
                input_slew=input_slew,
                output_load=output_load,
            )
            rows.extend(
                _sweep_report_rows(
                    report,
                    index,
                    map_liberty,
                    timing_liberty,
                    backend,
                    workers,
                    report_path,
                )
            )
        except (OSError, ValueError, RuntimeError) as error:
            rows.append(
                {
                    "library_index": index,
                    "design": top,
                    "requested_backend": backend,
                    "mapping_backend": backend,
                    "mapping_liberty": str(map_liberty),
                    "mapping_library_name": "",
                    "mapping_liberty_sha256": "",
                    "timing_liberty": str(timing_liberty),
                    "status": "failed",
                    "xabc_workers": workers,
                    "mapped_cell_count": "",
                    "cell_area": "",
                    "cell_count_by_type": "{}",
                    "analysis_kind": "",
                    "critical_path_delay_s": "",
                    "worst_setup_slack_s": "",
                    "setup_violations": "",
                    "hold_violations": "",
                    "power_estimate_w": "",
                    "synthesis_runtime_seconds": "",
                    "mapping_runtime_seconds": "",
                    "timing_runtime_seconds": "",
                    "total_runtime_seconds": "",
                    "report_json": str(report_path),
                    "error": str(error),
                }
            )
    with csv_path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=SWEEP_CSV_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return {
        "status": "failed" if any(row["status"] == "failed" for row in rows) else "passed",
        "library_count": len(map_liberties),
        "result_count": len(rows),
        "csv_output": str(csv_path),
        "results": rows,
    }


def _write_report(path: Path, report: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="action", required=True)
    run = subparsers.add_parser("run", help="synthesize, map, and analyze timing")
    run.add_argument("--rtl", required=True, type=_resolve_path)
    run.add_argument("--top", required=True)
    run.add_argument("--map-liberty", required=True, type=_resolve_path)
    run.add_argument("--liberty", required=True, type=_resolve_path, help="timing Liberty view")
    run.add_argument("--backend", choices=("stock-abc", "xabc", "compare"), default="xabc")
    run.add_argument("--out", required=True, type=_resolve_path)
    run.add_argument("--workers", type=int, default=4)
    run.add_argument("--frontend", choices=("slang", "verilog"), default="slang")
    run.add_argument("--pdk")
    run.add_argument("--clock-period")
    run.add_argument("--input-slew")
    run.add_argument("--output-load")
    sweep = subparsers.add_parser("sweep", help="map each supplied Liberty and write a CSV summary")
    sweep.add_argument("--rtl", required=True, type=_resolve_path)
    sweep.add_argument("--top", required=True)
    sweep.add_argument("--map-liberty", required=True, action="append", type=_resolve_path)
    sweep.add_argument("--liberty", required=True, type=_resolve_path, help="timing Liberty view")
    sweep.add_argument("--backend", choices=("stock-abc", "xabc", "compare"), default="xabc")
    sweep.add_argument("--out", required=True, type=_resolve_path)
    sweep.add_argument("--csv-output", type=_resolve_path)
    sweep.add_argument("--workers", type=int, default=4)
    sweep.add_argument("--frontend", choices=("slang", "verilog"), default="slang")
    sweep.add_argument("--pdk")
    sweep.add_argument("--clock-period")
    sweep.add_argument("--input-slew")
    sweep.add_argument("--output-load")
    args = parser.parse_args()
    if args.action == "run":
        try:
            report = run_flow(
                rtl=args.rtl,
                top=args.top,
                map_liberty=args.map_liberty,
                timing_liberty=args.liberty,
                backend=args.backend,
                out=args.out,
                workers=args.workers,
                frontend=args.frontend,
                pdk=args.pdk,
                clock_period=args.clock_period,
                input_slew=args.input_slew,
                output_load=args.output_load,
            )
        except (OSError, ValueError, RuntimeError) as error:
            print(f"Flow failed: {error}", file=sys.stderr)
            return 1
        print(json.dumps(report, indent=2))
        return 0
    if args.action == "sweep":
        try:
            report = run_sweep(
                rtl=args.rtl,
                top=args.top,
                map_liberties=args.map_liberty,
                timing_liberty=args.liberty,
                backend=args.backend,
                out=args.out,
                workers=args.workers,
                frontend=args.frontend,
                csv_output=args.csv_output,
                pdk=args.pdk,
                clock_period=args.clock_period,
                input_slew=args.input_slew,
                output_load=args.output_load,
            )
        except (OSError, ValueError, RuntimeError) as error:
            print(f"Liberty sweep failed: {error}", file=sys.stderr)
            return 1
        print(json.dumps({key: value for key, value in report.items() if key != "results"}, indent=2))
        return 0 if report["status"] == "passed" else 1
    parser.error(f"unknown action: {args.action}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
