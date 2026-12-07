#!/usr/bin/env python3
"""Run independent MMMC scenarios or analyze one common mapped implementation."""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import re
import sys
import time
from pathlib import Path

FLOW_MANAGER = Path(__file__).resolve().parents[1] / "flow_manager"
sys.path.insert(0, str(FLOW_MANAGER))
import flow
from liberty import load_liberty, validate_cell_compatibility

ROOT = Path(__file__).resolve().parents[2]
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
VALUE_RE = re.compile(r"^[+]?(?:\d+(?:\.\d*)?|\.\d+)(?:ps|ns|us|ms|s|fF|pF|nF)?$", re.I)


def _resolve(value: str | Path) -> Path:
    path = Path(value).expanduser()
    return path.resolve() if path.is_absolute() else (ROOT / path).resolve()


def _validate_id(value: str, kind: str) -> None:
    if not ID_RE.fullmatch(value):
        raise ValueError(f"Invalid {kind} identifier {value!r}; use letters, digits, dot, '_' or '-'.")


def _load_sdc(path: Path) -> dict[str, str | None]:
    if not path.is_file():
        raise FileNotFoundError(f"SDC file does not exist: {path}")
    constraints: dict[str, str | None] = {
        "clock_period": None,
        "input_slew": None,
        "output_load": None,
    }
    seen: set[str] = set()
    patterns = (
        ("clock_period", re.compile(
            r"^create_clock\s+-period\s+(\S+)(?:\s+-name\s+\S+)?(?:\s+\[get_ports\s+[^\]]+\])?$"
        )),
        ("input_slew", re.compile(r"^set_input_transition\s+(\S+)\s+\[all_inputs\]$")),
        ("output_load", re.compile(r"^set_load\s+(\S+)\s+\[all_outputs\]$")),
    )
    for line_number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        for key, pattern in patterns:
            match = pattern.fullmatch(line)
            if not match:
                continue
            if key in seen:
                raise ValueError(f"{path}:{line_number}: duplicate {key} constraint")
            value = match.group(1)
            if not VALUE_RE.fullmatch(value):
                raise ValueError(f"{path}:{line_number}: unsupported or invalid value {value!r}")
            if float(re.match(r"^[+]?(?:\d+(?:\.\d*)?|\.\d+)", value).group()) <= 0:
                raise ValueError(f"{path}:{line_number}: {key} must be positive")
            constraints[key] = value
            seen.add(key)
            break
        else:
            raise ValueError(
                f"{path}:{line_number}: unsupported SDC command; XSTA integration supports "
                "create_clock -period, set_input_transition [all_inputs], and "
                "set_load [all_outputs] only"
            )
    return constraints


def _check_pvt(corner_id: str, corner: dict, liberty_path: Path) -> dict:
    for key in ("process", "voltage", "temperature"):
        if key not in corner:
            raise ValueError(f"Corner {corner_id!r} is missing required {key!r} metadata")
    pvt = {key: corner[key] for key in ("process", "voltage", "temperature")}
    for key in ("voltage", "temperature"):
        try:
            pvt[key] = float(pvt[key])
        except (ValueError, TypeError) as error:
            raise ValueError(f"Corner {corner_id!r} {key} must be numeric") from error
    view = load_liberty(liberty_path)
    embedded: dict[str, str] = {}
    unverified_fields: set[str] = set()
    if view.operating_conditions:
        candidate_conditions = list(view.operating_conditions.items())
        matches = []
        for name, attrs in candidate_conditions:
            match = True
            candidate_unverified: set[str] = set()
            for key, attr in (
                ("process", "process"),
                ("voltage", "voltage"),
                ("temperature", "temperature"),
            ):
                if attr not in attrs:
                    candidate_unverified.add(key)
                    continue
                expected = pvt[key]
                try:
                    equal = abs(float(attrs[attr]) - float(expected)) <= 1e-6
                except (ValueError, TypeError):
                    if isinstance(expected, str) and not re.fullmatch(
                        r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)", expected
                    ):
                        equal = str(attrs[attr]).casefold() == expected.casefold()
                        if not equal and re.fullmatch(
                            r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)", attrs[attr]
                        ):
                            candidate_unverified.add(key)
                            equal = True
                    else:
                        candidate_unverified.add(key)
                        equal = key == "process"
                if not equal:
                    match = False
            if match:
                matches.append((name, attrs, candidate_unverified))
        if not matches:
            raise ValueError(
                f"Corner {corner_id!r} PVT metadata conflicts with operating_conditions "
                f"in {liberty_path}"
            )
        embedded = dict(matches[0][1])
        unverified_fields = matches[0][2]
    return {
        **pvt,
        "liberty_operating_conditions": embedded or None,
        "liberty_pvt_embedded": bool(embedded),
        "liberty_pvt_validation": (
            "partial" if unverified_fields else "matched"
        ) if embedded else "not_embedded",
        "liberty_pvt_unverified_fields": sorted(unverified_fields),
    }


def _scenario_inputs(
    config: dict, config_path: Path, build_dir: Path
) -> tuple[list[dict], dict]:
    if config.get("schema_version") != 1:
        raise ValueError("Unsupported MMMC scenario configuration schema_version")
    corners = config.get("corners")
    modes = config.get("modes")
    scenarios = config.get("scenarios")
    if not isinstance(corners, dict) or not isinstance(modes, dict) or not isinstance(scenarios, list):
        raise ValueError("Configuration requires object 'corners', object 'modes', and list 'scenarios'")
    if not scenarios:
        raise ValueError("No MMMC scenarios configured; add corners, modes, and scenario entries.")
    mapping = config.get("mapping")
    if not isinstance(mapping, dict) or not isinstance(mapping.get("corner"), str):
        raise ValueError("Configuration requires mapping.corner to select the shared implementation view")
    mapping_corner_id = mapping["corner"]
    _validate_id(mapping_corner_id, "mapping corner")
    mapping_backend = mapping.get("backend", "xabc")
    if mapping_backend not in {"xabc", "stock-abc"}:
        raise ValueError("The common implementation mapping backend must be 'xabc' or 'stock-abc'")

    def path_value(value: str) -> Path:
        value = value.replace("${BUILD_DIR}", str(build_dir))
        path = Path(value).expanduser()
        return path.resolve() if path.is_absolute() else (config_path.parent / path).resolve()

    prepared_corners = {}
    for corner_id, corner in corners.items():
        _validate_id(corner_id, "corner")
        if not isinstance(corner, dict) or not isinstance(corner.get("liberty"), str):
            raise ValueError(f"Corner {corner_id!r} requires a Liberty path")
        liberty = path_value(corner["liberty"])
        if not liberty.is_file():
            raise FileNotFoundError(f"Corner {corner_id!r} Liberty file does not exist: {liberty}")
        metadata = _check_pvt(corner_id, corner, liberty)
        mapping_liberty = path_value(corner.get("mapping_liberty", corner["liberty"]))
        if not mapping_liberty.is_file():
            raise FileNotFoundError(
                f"Corner {corner_id!r} mapping Liberty file does not exist: {mapping_liberty}"
            )
        prepared_corners[corner_id] = {
            **metadata,
            "liberty": liberty,
            "mapping_liberty": mapping_liberty,
        }

    prepared_modes = {}
    for mode_id, mode in modes.items():
        _validate_id(mode_id, "mode")
        if not isinstance(mode, dict) or not isinstance(mode.get("sdc"), str):
            raise ValueError(f"Mode {mode_id!r} requires an SDC path")
        sdc = path_value(mode["sdc"])
        prepared_modes[mode_id] = {
            "sdc": sdc,
            "constraints": _load_sdc(sdc),
        }

    prepared = []
    seen_ids = set()
    for scenario in scenarios:
        if not isinstance(scenario, dict):
            raise ValueError("Each scenario must be an object")
        scenario_id = scenario.get("id")
        _validate_id(scenario_id, "scenario")
        if scenario_id in seen_ids:
            raise ValueError(f"Duplicate scenario identifier {scenario_id!r}")
        seen_ids.add(scenario_id)
        mode_id = scenario.get("mode")
        corner_id = scenario.get("corner")
        if mode_id not in prepared_modes:
            raise ValueError(f"Scenario {scenario_id!r} refers to unknown mode {mode_id!r}")
        if corner_id not in prepared_corners:
            raise ValueError(f"Scenario {scenario_id!r} refers to unknown corner {corner_id!r}")
        prepared.append(
            {
                "id": scenario_id,
                "mode_id": mode_id,
                "corner_id": corner_id,
                "mode": prepared_modes[mode_id],
                "corner": prepared_corners[corner_id],
            }
        )
    if mapping_corner_id not in prepared_corners:
        raise ValueError(f"Mapping refers to unknown corner {mapping_corner_id!r}")
    return prepared, {
        "corner_id": mapping_corner_id,
        "corner": prepared_corners[mapping_corner_id],
        "backend": mapping_backend,
    }


def _run_common(
    scenarios: list[dict],
    mapping: dict,
    rtl: Path | list[Path] | tuple[Path, ...],
    top: str,
    out: Path,
    frontend: str,
    mapping_workers: int,
    max_workers: int,
    timeout_seconds: int = 3600,
) -> tuple[list[dict], dict]:
    corner = mapping["corner"]
    mapping_base = flow.run_flow(
        rtl,
        top,
        corner["mapping_liberty"],
        corner["liberty"],
        mapping["backend"],
        out / "common_mapping",
        mapping_workers,
        frontend,
        pdk=mapping["corner_id"],
        analyze_timing=False,
        timeout_seconds=timeout_seconds,
    )
    mapped_netlist = Path(mapping_base["artifacts"]["mapped_netlist"])
    cell_counts, _ = flow._cell_data(mapped_netlist, top)
    used_cells = set(cell_counts)
    mapping_view = load_liberty(corner["mapping_liberty"])
    mapping_summary = {
        "corner": mapping["corner_id"],
        "backend": mapping["backend"],
        "mapping_liberty": str(corner["mapping_liberty"]),
        "timing_liberty": str(corner["liberty"]),
        "mapping_artifacts": mapping_base["artifacts"],
        "synthesis_statistics": mapping_base["synthesis_statistics"],
        "runtime_seconds": mapping_base["runtime_seconds"],
        "rtl": mapping_base["rtl"],
        "rtl_sha256": mapping_base["rtl_sha256"],
        "frontend": mapping_base["frontend"],
        "tool_versions": mapping_base["tool_versions"],
    }

    def run_scenario(scenario: dict) -> dict:
        target_corner = scenario["corner"]
        scenario_out = out / "common_timing" / scenario["id"]
        timing_view = load_liberty(target_corner["liberty"])
        validate_cell_compatibility(mapping_view, timing_view, used_cells)
        timing, elapsed, timing_report = flow._run_timing(
            mapped_netlist,
            target_corner["liberty"],
            scenario_out,
            **scenario["mode"]["constraints"],
            timeout_seconds=timeout_seconds,
        )
        return {
            "scenario_id": scenario["id"],
            "mode": scenario["mode_id"],
            "corner": scenario["corner_id"],
            "corner_metadata": {
                key: value
                for key, value in target_corner.items()
                if key not in {"liberty", "mapping_liberty"}
            },
            "sdc": str(scenario["mode"]["sdc"]),
            "constraints_applied": scenario["mode"]["constraints"],
            "mapping_scope": "single_common_mapped_netlist",
            "result": {
                "design": top,
                "pdk": scenario["corner_id"],
                "mapping_backend": mapping["backend"],
                "mapped_netlist": str(mapped_netlist),
                "mapped_netlist_sha256": flow._sha256(mapped_netlist),
                "mapping_corner": mapping["corner_id"],
                "mapping_liberty": str(corner["mapping_liberty"]),
                "timing_liberty": str(target_corner["liberty"]),
                "rtl": mapping_base["rtl"],
                "rtl_sha256": mapping_base["rtl_sha256"],
                "frontend": mapping_base["frontend"],
                "tool_versions": mapping_base["tool_versions"],
                "synthesis_statistics": mapping_base["synthesis_statistics"],
                "timing": timing,
                "runtime_seconds": {"timing": elapsed},
                "artifacts": {
                    "mapped_netlist": str(mapped_netlist),
                    "timing_report": str(timing_report),
                    "timing_log": str(scenario_out / "xsta.log"),
                    "mapping_artifacts": mapping_base["artifacts"],
                },
                "verification": {"status": "not_run"},
            },
        }

    results = []
    failures = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        future_map = {pool.submit(run_scenario, scenario): scenario for scenario in scenarios}
        for future in concurrent.futures.as_completed(future_map):
            scenario = future_map[future]
            try:
                results.append(future.result())
            except Exception as error:
                failures.append(
                    {
                        "scenario_id": scenario["id"],
                        "mode": scenario["mode_id"],
                        "corner": scenario["corner_id"],
                        "mapping_scope": "single_common_mapped_netlist",
                        "status": "failed",
                        "error": str(error),
                    }
                )
    results.extend(failures)
    results.sort(key=lambda result: result["scenario_id"])
    return results, mapping_summary


def run_manager(
    config_path: Path,
    rtl: Path | list[Path] | tuple[Path, ...],
    top: str,
    out: Path,
    frontend: str,
    build_dir: Path | None = None,
    mapping_liberty_override: Path | None = None,
    backend_override: str | None = None,
    mapping_workers_override: int | None = None,
    max_workers_override: int | None = None,
    timeout_seconds: int = 3600,
) -> dict:
    config = json.loads(config_path.read_text(encoding="utf-8"))
    if mapping_liberty_override is not None:
        mapping_corner = config.get("mapping", {}).get("corner")
        if mapping_corner not in config.get("corners", {}):
            raise ValueError("Cannot override mapping Liberty without a valid mapping.corner")
        config["corners"][mapping_corner]["mapping_liberty"] = str(
            Path(mapping_liberty_override).expanduser().resolve()
        )
    if backend_override is not None:
        if backend_override not in {"xabc", "stock-abc"}:
            raise ValueError("MMMC backend override must be xabc or stock-abc")
        config.setdefault("mapping", {})["backend"] = backend_override
    for key, override in (
        ("mapping_workers", mapping_workers_override),
        ("max_workers", max_workers_override),
    ):
        if override is not None:
            if override < 1:
                raise ValueError(f"{key} override must be positive")
            config[key] = override
    if timeout_seconds < 1:
        raise ValueError("timeout_seconds must be positive")
    build_dir = build_dir or ROOT / "build"
    scenarios, mapping = _scenario_inputs(config, config_path, build_dir)
    max_workers = int(config.get("max_workers", 1))
    mapping_workers = int(config.get("mapping_workers", 4))
    if max_workers < 1 or mapping_workers < 1:
        raise ValueError("max_workers and mapping_workers must be positive integers")
    start = time.monotonic()
    try:
        results, mapping_summary = _run_common(
            scenarios,
            mapping,
            rtl,
            top,
            out,
            frontend,
            mapping_workers,
            max_workers,
            timeout_seconds,
        )
    except Exception as error:
        results = [
            {
                "scenario_id": scenario["id"],
                "mode": scenario["mode_id"],
                "corner": scenario["corner_id"],
                "mapping_scope": "single_common_mapped_netlist",
                "status": "failed",
                "error": str(error),
            }
            for scenario in scenarios
        ]
        mapping_summary = {
            "corner": mapping["corner_id"],
            "backend": mapping["backend"],
            "status": "failed",
            "error": str(error),
        }
    wall_time = time.monotonic() - start

    successful = [item for item in results if item.get("status") != "failed"]
    delays = [
        (item["result"]["timing"]["critical_path_delay_s"], item["scenario_id"])
        for item in successful
        if item.get("result", {}).get("timing", {}).get("critical_path_delay_s") is not None
    ]
    worst = max(delays, default=(None, None))
    timing_runtime = sum(
        item.get("result", {}).get("runtime_seconds", {}).get("timing", 0.0)
        for item in successful
    )
    mapping_runtime = mapping_summary.get("runtime_seconds", {}).get("total", 0.0)
    report = {
        "schema_version": 1,
        "design": top,
        "execution_mode": "single_common_mapped_netlist",
        "mapping": mapping_summary,
        "status": "failed" if any(item.get("status") == "failed" for item in results) else "passed",
        "worst_case_scenario": worst[1],
        "worst_case_critical_path_delay_s": worst[0],
        "scenarios": results,
        "runtime": {
            "wall_time_seconds": wall_time,
            "mapping_seconds": mapping_runtime,
            "summed_timing_seconds": timing_runtime,
            "timing_workers": max_workers,
            "mapping_workers_per_job": mapping_workers,
        },
        "limitations": [
            "XSTA timing is a pre-layout estimate; no placement or routing parasitics are modeled.",
            "This XSTA interface supports only a subset of SDC constraints.",
            "Power and summarized setup/hold violation counts are not reported by this flow.",
        ],
    }
    out.mkdir(parents=True, exist_ok=True)
    report_path = out / "mcmm_report.json"
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="action", required=True)
    run = subparsers.add_parser("run", help="execute configured MMMC scenarios")
    run.add_argument("--config", type=_resolve, required=True)
    run.add_argument("--rtl", type=_resolve, required=True)
    run.add_argument("--top", required=True)
    run.add_argument("--out", type=_resolve, required=True)
    run.add_argument("--frontend", choices=("slang", "verilog"), default="slang")
    run.add_argument("--build-dir", type=_resolve, default=ROOT / "build")
    args = parser.parse_args()
    try:
        report = run_manager(
            args.config,
            args.rtl,
            args.top,
            args.out,
            args.frontend,
            args.build_dir,
        )
    except (OSError, ValueError, RuntimeError) as error:
        print(f"MMMC execution failed: {error}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
