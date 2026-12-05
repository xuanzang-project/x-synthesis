from __future__ import annotations

from collections import defaultdict
from statistics import median


def summarize_history(experiments: list[dict], design: str | None = None) -> list[dict]:
    groups: dict[tuple[str, str, str], list[dict]] = defaultdict(list)
    for experiment in experiments:
        if experiment.get("status") != "completed" or not experiment.get("result"):
            continue
        if design is not None and experiment.get("design") != design:
            continue
        result = experiment["result"]
        formal_status = result.get("formal", {}).get("status", "not_run")
        analysis = result.get("analysis", {}).get("results", [])
        if not analysis:
            continue
        metrics = analysis[0]
        configuration = experiment.get("configuration", {})
        key = (
            experiment.get("design", "unknown"),
            configuration.get("backend", metrics.get("mapping_backend", "unknown")),
            configuration.get("mapping_library", metrics.get("mapping_library", "unknown")),
        )
        groups[key].append(
            {
                "formal_status": formal_status,
                "area": metrics.get("area"),
                "delay": metrics.get("delay"),
            }
        )
    summaries = []
    for (design_name, backend, library), entries in sorted(groups.items()):
        formally_validated = [item for item in entries if item["formal_status"] == "passed"]
        areas = [item["area"] for item in formally_validated if item["area"] is not None]
        delays = [item["delay"] for item in formally_validated if item["delay"] is not None]
        summaries.append(
            {
                "design": design_name,
                "backend": backend,
                "mapping_library": library,
                "experiment_count": len(entries),
                "formal_pass_count": len(formally_validated),
                "formal_failure_count": sum(
                    item["formal_status"] == "failed" for item in entries
                ),
                "median_area": median(areas) if areas else None,
                "median_delay_s": median(delays) if delays else None,
                "evidence_status": "measured_historical_summary",
            }
        )
    return summaries
