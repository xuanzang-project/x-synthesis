#!/usr/bin/env python3
"""Collect synthesis, MMMC, and verification JSON reports."""

import argparse
import json
import sys
from pathlib import Path


def _classify(path: Path, data: dict) -> tuple[str, str, str]:
    if path.name == "mcmm_report.json":
        return "mcmm", str(data.get("design", "unknown")), str(data.get("status", "unknown"))
    if path.name == "verification.json":
        return "verification", str(data.get("design", "unknown")), str(data.get("status", "unknown"))
    if path.name == "report.json":
        status = "failed" if data.get("errors") else "passed"
        return "synthesis", str(data.get("design", "unknown")), status
    raise ValueError(f"Unrecognized report filename: {path}")


def aggregate(input_dir: Path, output: Path) -> dict:
    if not input_dir.is_dir():
        raise FileNotFoundError(f"Report input directory does not exist: {input_dir}")
    reports = []
    errors = []
    for path in sorted(input_dir.rglob("*.json")):
        if path.resolve() == output.resolve():
            continue
        if path.name not in {"report.json", "mcmm_report.json", "verification.json"}:
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("JSON root must be an object")
            kind, design, status = _classify(path, data)
            reports.append(
                {
                    "kind": kind,
                    "design": design,
                    "status": status,
                    "path": str(path.resolve()),
                    "report": data,
                }
            )
        except (OSError, json.JSONDecodeError, ValueError) as error:
            errors.append({"path": str(path.resolve()), "error": str(error)})
    if not reports and not errors:
        errors.append({"path": str(input_dir.resolve()), "error": "No recognized report files found"})
    result = {
        "schema_version": 1,
        "status": "failed" if errors or any(item["status"] == "failed" for item in reports) else "passed",
        "report_count": len(reports),
        "failure_count": sum(item["status"] == "failed" for item in reports) + len(errors),
        "reports": reports,
        "errors": errors,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = aggregate(args.input.resolve(), args.output.resolve())
    except (OSError, ValueError) as error:
        print(f"Report aggregation failed: {error}", file=sys.stderr)
        return 1
    print(json.dumps({key: value for key, value in report.items() if key != "reports"}, indent=2))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
