from __future__ import annotations

from .models import ConstraintSpec


SUPPORTED_FLOW_FIELDS = {
    "clock_port",
    "clock_period_ns",
    "input_transition_ps",
    "output_load_ff",
}


def validate_constraints(spec: ConstraintSpec) -> dict:
    values = spec.model_dump()
    unsupported = [
        name
        for name in values
        if name not in SUPPORTED_FLOW_FIELDS
        and (values[name] not in (None, [], {}))
    ]
    missing = []
    if spec.clock_period_ns is None:
        missing.append("clock_period_ns")
    if spec.clock_period_ns is not None and not spec.clock_port:
        missing.append("clock_port")
    valid = not unsupported
    sdc = []
    if spec.clock_period_ns is not None and spec.clock_port:
        sdc.append(
            f"create_clock -period {spec.clock_period_ns:g}ns "
            f"[get_ports {spec.clock_port}]"
        )
    if spec.input_transition_ps is not None:
        sdc.append(f"set_input_transition {spec.input_transition_ps:g}ps [all_inputs]")
    if spec.output_load_ff is not None:
        sdc.append(f"set_load {spec.output_load_ff:g}fF [all_outputs]")
    return {
        "valid": valid,
        "complete_for_timing": not missing and valid,
        "missing_information": missing,
        "unsupported_constraints": unsupported,
        "supported_subset": sorted(SUPPORTED_FLOW_FIELDS),
        "generated_sdc": "\n".join(sdc) + ("\n" if sdc else ""),
        "warnings": (
            ["Generated SDC covers only the documented XSTA global-constraint subset."]
            if sdc
            else []
        ),
    }
