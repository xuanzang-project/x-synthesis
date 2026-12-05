from __future__ import annotations

from ..experiment_manager.history import summarize_history


def recommend(
    analysis: dict,
    history: list[dict] | None = None,
    objective: str = "balanced",
) -> list[dict]:
    history = history or []
    rows = analysis.get("results", [])
    if not rows:
        return []
    baseline = rows[0]
    recommendations = []
    if objective == "area":
        target = "area"
    elif objective in {"timing", "mcmm"}:
        target = "delay"
    elif baseline.get("delay") is None:
        target = "area"
    else:
        target = "balanced"
    hypothesis = "An independent mapper may expose a better area-delay point for this design and library."
    strategy = "compare_backends"
    effect = "May improve delay or area; the result must be measured and may regress either metric."
    validation = "Run an independent backend mapping and compare measured area and pre-layout delay."
    recommendation = {
        "hypothesis": hypothesis,
        "target_metric": target,
        "expected_effect": effect,
        "risk": "The alternate mapper may worsen area, delay, or both; XSTA results are pre-layout estimates.",
        "strategy": strategy,
        "validation_method": validation,
        "confidence": 0.25,
        "evidence_status": "theoretical_not_experimentally_validated",
        "historical_evidence": summarize_history(history, baseline.get("design")),
    }
    recommendations.append(recommendation)
    return recommendations
