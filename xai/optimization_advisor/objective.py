from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any


@dataclass(frozen=True)
class Objective:
    mode: str = "balanced"
    max_area: float | None = None
    max_delay: float | None = None

    def __post_init__(self):
        if self.mode not in {"timing", "area", "balanced", "mcmm"}:
            raise ValueError("objective mode must be timing, area, balanced, or mcmm")
        if self.max_area is not None and (
            not math.isfinite(self.max_area) or self.max_area <= 0
        ):
            raise ValueError("max_area must be positive")
        if self.max_delay is not None and (
            not math.isfinite(self.max_delay) or self.max_delay <= 0
        ):
            raise ValueError("max_delay must be positive")


def evaluate(result: dict[str, Any], objective: Objective) -> dict:
    area = result.get("area")
    delay = result.get("delay")
    required = set({
        "timing": ("delay",),
        "area": ("area",),
        "balanced": ("area", "delay"),
        "mcmm": ("delay",),
    }[objective.mode])
    if objective.max_area is not None:
        required.add("area")
    if objective.max_delay is not None:
        required.add("delay")
    metrics = {"area": area, "delay": delay}
    missing = sorted(key for key in required if metrics[key] is None)
    constraints = {
        "max_area": objective.max_area is None or (area is not None and area <= objective.max_area),
        "max_delay": objective.max_delay is None or (delay is not None and delay <= objective.max_delay),
    }
    required_constraints_present = (
        (objective.max_area is None or area is not None)
        and (objective.max_delay is None or delay is not None)
    )
    feasible = not missing and required_constraints_present and all(constraints.values())
    if objective.mode == "timing":
        score = delay
    elif objective.mode == "area":
        score = area
    elif objective.mode == "balanced":
        score = area * delay if area is not None and delay is not None else None
    else:
        score = delay
    return {
        "objective": objective.mode,
        "score": score,
        "feasible": feasible,
        "constraints": constraints,
        "missing_metrics": missing,
        "status": "evaluated" if not missing else "incomplete",
    }
