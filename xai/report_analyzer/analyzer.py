from __future__ import annotations

import csv
import json
import math
import re
from pathlib import Path
from typing import Any


def _number(value: Any) -> float | int | None:
    if isinstance(value, bool) or value is None or value == "":
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(result):
        return None
    return int(result) if result.is_integer() else result


def _metric(
    value: Any,
    source: str,
    units: str | None = None,
    quality: str = "measured",
) -> dict:
    return {
        "value": value,
        "quality": quality if value is not None else "unavailable",
        "source": source if value is not None else None,
        "units": units,
    }


def _load_data(source: dict | Path | str) -> tuple[dict, str]:
    if isinstance(source, dict):
        return source, "report_json"
    path = Path(source)
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8", newline="") as stream:
            rows = list(csv.DictReader(stream))
        if not rows:
            raise ValueError(f"CSV report contains no data rows: {path}")
        return {"sweep_results": rows}, "sweep_csv"
    if path.suffix.lower() in {".txt", ".rpt"}:
        return {
            "design": path.stem,
            "timing": parse_timing_text(
                path.read_text(encoding="utf-8", errors="replace")
            ),
        }, "xsta_timing_text"
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Report JSON root must be an object: {path}")
    return data, "report_json"


def _from_sweep(data: dict) -> list[dict]:
    rows = data.get("sweep_results", [])
    output = []
    for row in rows:
        cells: dict[str, int] = {}
        raw_cells = row.get("cell_count_by_type")
        if raw_cells:
            try:
                parsed = json.loads(raw_cells) if isinstance(raw_cells, str) else raw_cells
                if isinstance(parsed, dict):
                    cells = {str(key): int(value) for key, value in parsed.items()}
            except (TypeError, ValueError, json.JSONDecodeError):
                cells = {}
        output.append(
            {
                "design": row.get("design"),
                "mapping_backend": row.get("mapping_backend"),
                "liberty": {
                    "mapping": row.get("mapping_liberty"),
                    "mapping_library_name": row.get("mapping_library_name"),
                },
                "status": row.get("status"),
                "synthesis_statistics": {
                    "cell_area": _number(row.get("cell_area")),
                    "mapped_cell_count": _number(row.get("mapped_cell_count")),
                    "cell_count_by_type": cells,
                },
                "timing": {
                    "analysis_kind": row.get("analysis_kind") or None,
                    "critical_path_delay_s": _number(row.get("critical_path_delay_s")),
                    "worst_setup_slack_s": _number(row.get("worst_setup_slack_s")),
                    "setup_violations": _number(row.get("setup_violations")),
                    "hold_violations": _number(row.get("hold_violations")),
                    "power_estimate_w": _number(row.get("power_estimate_w")),
                },
                "runtime_seconds": {
                    "total": _number(row.get("total_runtime_seconds")),
                },
                "errors": [row["error"]] if row.get("error") else [],
            }
        )
    return output


def _report_items(data: dict, source_kind: str) -> list[dict]:
    if source_kind == "sweep_csv":
        return _from_sweep(data)
    if isinstance(data.get("comparison"), dict):
        return [
            {**item, "mapping_backend": backend}
            for backend, item in sorted(data["comparison"].items())
        ]
    if data.get("execution_mode") == "single_common_mapped_netlist":
        mapping = data.get("mapping", {})
        scenarios = data.get("scenarios", [])
        if scenarios:
            return [
                {
                    "design": data.get("design"),
                    "mapping_backend": mapping.get("backend"),
                    "liberty": {
                        "mapping": mapping.get("mapping_liberty"),
                        "mapping_library_name": mapping.get("mapping_library_name"),
                    },
                    "timing_corner": scenario.get("corner"),
                    "status": scenario.get("status", "passed"),
                    "synthesis_statistics": scenario.get("result", {}).get(
                        "synthesis_statistics",
                        mapping.get("synthesis_statistics", {}),
                    ),
                    "timing": scenario.get("result", {}).get("timing", {}),
                    "runtime_seconds": scenario.get("result", {}).get(
                        "runtime_seconds", {}
                    ),
                    "errors": [scenario["error"]] if scenario.get("error") else [],
                }
                for scenario in scenarios
            ]
        return [
            {
                "design": data.get("design"),
                "mapping_backend": mapping.get("backend"),
                "liberty": {
                    "mapping": mapping.get("mapping_liberty"),
                    "mapping_library_name": mapping.get("mapping_library_name"),
                },
                "synthesis_statistics": data.get("synthesis_statistics", {}),
                "timing": {
                    "critical_path_delay_s": data.get(
                        "worst_case_critical_path_delay_s"
                    ),
                    "worst_setup_slack_s": None,
                },
                "runtime_seconds": data.get("runtime", {}),
                "status": data.get("status"),
                "errors": [],
            }
        ]
    return [data]


def _analyze_item(item: dict, source_kind: str, index: int) -> dict:
    stats = item.get("synthesis_statistics", {})
    timing = item.get("timing", {})
    cells = stats.get("cell_count_by_type", {})
    if not isinstance(cells, dict):
        cells = {}
    cells = {
        str(name): count
        for name, raw_count in cells.items()
        if isinstance((count := _number(raw_count)), int) and count >= 0
    }
    cell_count = _number(stats.get("mapped_cell_count"))
    if cell_count is None and cells:
        cell_count = sum(cells.values())
    cell_area = _number(stats.get("cell_area"))
    sequential_area = _number(stats.get("sequential_cell_area"))
    comb_area = _number(stats.get("combinational_cell_area"))
    delay = _number(timing.get("critical_path_delay_s"))
    slack = _number(timing.get("worst_setup_slack_s"))
    violations = {
        key: _number(timing.get(key))
        for key in ("setup_violations", "hold_violations")
    }
    buffer_count = sum(count for name, count in cells.items() if "buf" in name.lower())
    available = sum(value is not None for value in (cell_area, cell_count, delay, slack))
    bottlenecks = []
    if delay is None:
        bottlenecks.append(
            {
                "metric": "delay",
                "finding": "No critical-path delay was present in the report.",
                "evidence": "unavailable",
            }
        )
    elif slack is not None and slack < 0:
        bottlenecks.append(
            {
                "metric": "timing",
                "finding": "Reported setup slack is negative.",
                "evidence": "estimated",
                "value": slack,
                "units": "s",
            }
        )
    if cell_area is None:
        bottlenecks.append(
            {
                "metric": "area",
                "finding": "Mapped cell area was not reported.",
                "evidence": "unavailable",
            }
        )
    return {
        "design": item.get("design", "unknown"),
        "mapping_backend": item.get("mapping_backend"),
        "mapping_library": item.get("liberty", {}).get("mapping"),
        "mapping_library_name": item.get("liberty", {}).get("mapping_library_name"),
        "status": item.get("status", "unknown"),
        "area": cell_area,
        "delay": delay,
        "critical_path": {
            "delay": _metric(delay, "XSTA report", "s", quality="estimated"),
            "worst_setup_slack": _metric(slack, "XSTA report", "s", quality="estimated"),
        },
        "metrics": {
            "total_cell_area": _metric(
                cell_area,
                "mapped synthesis statistics",
                "Liberty area units",
                quality="estimated",
            ),
            "sequential_cell_area": _metric(
                sequential_area,
                "mapped synthesis statistics",
                "Liberty area units",
                quality="estimated",
            ),
            "combinational_cell_area": _metric(
                comb_area,
                "mapped synthesis statistics",
                "Liberty area units",
                quality="estimated",
            ),
            "cell_count": _metric(cell_count, "mapped synthesis statistics", "cells"),
            "cell_distribution": _metric(cells or None, "mapped synthesis statistics"),
            "buffer_count": _metric(
                buffer_count if cells else None,
                "buffer-like cell names in mapped cell type counts",
                "cells",
                quality="estimated",
            ),
            "fanout": _metric(None, "not provided by current reports"),
            "logic_depth": _metric(None, "not provided by current reports"),
            "timing_corner": _metric(item.get("timing_corner"), "report metadata"),
            "mapping_library": _metric(
                item.get("liberty", {}).get("mapping") or item.get("liberty", {}).get("mapping_library_name"),
                "report metadata",
            ),
            "setup_violations": _metric(violations["setup_violations"], "XSTA report", "violations"),
            "hold_violations": _metric(violations["hold_violations"], "XSTA report", "violations"),
            "power": _metric(_number(timing.get("power_estimate_w")), "XSTA report", "W"),
        },
        "violations": [
            {"type": key, "count": value, "evidence": "measured"}
            for key, value in violations.items()
            if value is not None and value > 0
        ],
        "bottlenecks": bottlenecks,
        "confidence": round(available / 4, 2),
        "evidence_kind": source_kind,
        "runtime_seconds": _number(item.get("runtime_seconds", {}).get("total")),
        "errors": item.get("errors", []),
        "analysis_index": index,
    }


def analyze_report(source: dict | Path | str) -> dict:
    data, source_kind = _load_data(source)
    items = _report_items(data, source_kind)
    if not items:
        raise ValueError("Report contains no synthesis or timing result entries")
    results = [_analyze_item(item, source_kind, index) for index, item in enumerate(items)]
    return {
        "schema_version": 1,
        "design": data.get("design", results[0]["design"]),
        "source_kind": source_kind,
        "result_count": len(results),
        "results": results,
        "limitations": [
            "Sequential/combinational area, fanout, logic depth, and power remain unavailable unless explicitly present in source reports.",
            "XSTA delay and slack are pre-layout estimates, not signoff timing.",
        ],
    }


def parse_timing_text(text: str) -> dict:
    patterns = {
        "critical_path_delay_s": re.compile(
            r"Data arrival:\s*([-+]?\d+(?:\.\d+)?)\s*ps", re.IGNORECASE
        ),
        "worst_setup_slack_s": re.compile(
            r"Setup slack:\s*([-+]?\d+(?:\.\d+)?)\s*ps", re.IGNORECASE
        ),
    }
    parsed = {}
    for key, pattern in patterns.items():
        match = pattern.search(text)
        parsed[key] = float(match.group(1)) * 1e-12 if match else None
    return parsed
