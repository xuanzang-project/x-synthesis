from __future__ import annotations


def pareto_frontier(results: list[dict]) -> list[dict]:
    candidates = [
        item
        for item in results
        if isinstance(item.get("area"), (float, int))
        and isinstance(item.get("delay"), (float, int))
        and item.get("status", "passed") == "passed"
    ]
    frontier = []
    for candidate in candidates:
        dominated = any(
            other is not candidate
            and other["area"] <= candidate["area"]
            and other["delay"] <= candidate["delay"]
            and (other["area"] < candidate["area"] or other["delay"] < candidate["delay"])
            for other in candidates
        )
        if not dominated:
            frontier.append(candidate)
    return sorted(frontier, key=lambda item: (item["area"], item["delay"]))
