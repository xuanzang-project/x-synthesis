from __future__ import annotations

from pathlib import Path

from orchestration.flow_manager import tool_config

from .constraints import validate_constraints
from .models import ConstraintSpec


def build_flow_plan(project: dict, request: dict, pdk: dict | None) -> dict:
    tools = tool_config.discover()
    constraints = ConstraintSpec.model_validate(project.get("constraints", {}))
    constraint_report = validate_constraints(constraints)
    libraries = [Path(path).expanduser().resolve() for path in request["mapping_liberties"]]
    timing = Path(request["timing_liberty"]).expanduser().resolve()
    scenario = (
        Path(request["scenario_config"]).expanduser().resolve()
        if request.get("scenario_config")
        else None
    )
    missing_inputs = [
        str(path) for path in [*libraries, timing, *([scenario] if scenario else [])]
        if not path.is_file()
    ]
    backend_tools_ready = all(
        tools["xabc"]["path"] if backend == "xabc" else tools["yosys"]["path"]
        for backend in request["backends"]
    )
    tool_ready = bool(tools["yosys"]["path"] and tools["xsta"]["path"] and backend_tools_ready)
    timing_ready = constraint_report["valid"] and (
        request["objective"] == "area"
        or constraint_report["complete_for_timing"]
    )
    if request["objective"] == "mcmm":
        timing_ready = timing_ready and scenario is not None
    inputs_ready = not missing_inputs
    stage_specs = [
        ("project_validation", "Project inputs", "ready", "Project and RTL paths are registered."),
        (
            "pdk_validation",
            "PDK resource inspection",
            "inventory_only" if pdk else "blocked",
            "Registered PDK resources are inventoried; exact selected-view compatibility remains to be verified."
            if pdk else "No PDK is registered for this project.",
        ),
        (
            "rtl_analysis",
            "RTL architecture analysis",
            "ready" if tools["yosys"]["path"] else "blocked",
            "Yosys is available for elaboration-based structural analysis."
            if tools["yosys"]["path"] else "Yosys is not available.",
        ),
        (
            "constraint_validation",
            "Timing constraint validation",
            "ready" if timing_ready else "blocked",
            (
                "Supported constraints are valid; area-only optimization does not require a clock period."
                if request["objective"] == "area" and timing_ready
                else "Required timing information is present for the selected objective."
                if timing_ready
                else "Timing constraints are incomplete or include commands outside the supported XSTA subset."
            ),
        ),
        (
            "baseline_synthesis",
            "Baseline synthesis and mapping",
            "ready" if inputs_ready and tool_ready else "blocked",
            "Selected mapping/timing files and required mapper tools are available."
            if inputs_ready and tool_ready else "A selected file or required synthesis/timing tool is unavailable.",
        ),
        (
            "formal_verification",
            "Combinational equivalence check",
            "ready" if tools["yosys"]["path"] else "blocked",
            "Yosys is available; sequential designs are rejected by the current equivalence adapter."
            if tools["yosys"]["path"] else "Yosys is not available.",
        ),
        (
            "timing_analysis",
            "Pre-layout timing analysis",
            "ready" if inputs_ready and tools["xsta"]["path"] and timing_ready else "blocked",
            "XSTA will analyze the mapped design using the supported constraint subset."
            if inputs_ready and tools["xsta"]["path"] and timing_ready
            else "Requires compatible input files, XSTA, and supported timing constraints.",
        ),
        (
            "optimization",
            "Independent mapping experiments",
            "ready" if inputs_ready and tool_ready and timing_ready else "blocked",
            "The existing XAI engine can run isolated, measured candidates."
            if inputs_ready and tool_ready and timing_ready
            else "Blocked until synthesis inputs, tools, and required timing information are available.",
        ),
        (
            "physical_design",
            "Physical implementation and signoff",
            "unavailable",
            "OpenROAD, routing, extraction, DRC/LVS, and post-route STA are not implemented in this integration.",
        ),
    ]
    stages = [
        {"stage": key, "name": label, "status": status, "explanation": explanation}
        for key, label, status, explanation in stage_specs
    ]
    return {
        "status": (
            "ready"
            if all(stage["status"] in {"ready", "inventory_only", "unavailable"} for stage in stages)
            else "blocked"
        ),
        "approval_required": True,
        "project_id": project["project_id"],
        "objective": request["objective"],
        "configuration": request,
        "stages": stages,
        "constraints": constraint_report,
        "selected_resources": {
            "mapping_liberties": [str(path) for path in libraries],
            "timing_liberty": str(timing),
            "scenario_config": str(scenario) if scenario else None,
            "pdk_id": project.get("pdk_id"),
        },
        "missing_files": missing_inputs,
        "limitations": [
            "No EDA job is launched until a ready plan is explicitly approved.",
            "XSTA timing is pre-layout, and Liberty cell area is not physical area.",
            "Physical implementation, power signoff, routing, extraction, DRC, and LVS are unavailable.",
        ],
    }
