from __future__ import annotations

import re
import sys
from pathlib import Path

FLOW_MANAGER = Path(__file__).resolve().parents[2] / "orchestration/flow_manager"
CORNER_MANAGER = Path(__file__).resolve().parents[2] / "orchestration/corner_manager"
sys.path.insert(0, str(FLOW_MANAGER))
sys.path.insert(0, str(CORNER_MANAGER))
import flow
import manager
from .formal import run_equivalence

TOP_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class FlowRunner:
    """Run only the existing fixed Flow Manager pipeline in an isolated directory."""

    def __init__(self, workspace_root: str | Path, timeout_seconds: int = 3600):
        self.workspace_root = Path(workspace_root).expanduser().resolve()
        self.workspace_root.mkdir(parents=True, exist_ok=True)
        if timeout_seconds < 1:
            raise ValueError("timeout_seconds must be positive")
        self.timeout_seconds = timeout_seconds

    def run_mapping(
        self,
        rtl: str | Path | list[str | Path] | tuple[str | Path, ...],
        top: str,
        mapping_liberty: str | Path,
        timing_liberty: str | Path,
        backend: str,
        out: str | Path,
        workers: int = 4,
        frontend: str = "slang",
        clock_period: str | None = None,
        input_slew: str | None = None,
        output_load: str | None = None,
    ) -> dict:
        if not TOP_RE.fullmatch(top):
            raise ValueError("Invalid top-module identifier")
        if backend not in {"xabc", "stock-abc"}:
            raise ValueError("backend must be xabc or stock-abc")
        target = Path(out).expanduser().resolve()
        if target == self.workspace_root or self.workspace_root not in target.parents:
            raise ValueError("Flow output must be under the configured XAI workspace")
        configured_sources = rtl if isinstance(rtl, (list, tuple)) else [rtl]
        sources = [Path(source).expanduser().resolve() for source in configured_sources]
        mapping = Path(mapping_liberty).expanduser().resolve()
        timing = Path(timing_liberty).expanduser().resolve()
        for label, path in (
            ("mapping Liberty", mapping),
            ("timing Liberty", timing),
        ):
            if not path.is_file():
                raise FileNotFoundError(f"{label} does not exist: {path}")
        if not sources:
            raise ValueError("At least one RTL source file is required")
        for source in sources:
            if not source.is_file():
                raise FileNotFoundError(f"RTL source does not exist: {source}")
        return flow.run_flow(
            rtl=sources[0] if len(sources) == 1 else sources,
            top=top,
            map_liberty=mapping,
            timing_liberty=timing,
            backend=backend,
            out=target,
            workers=workers,
            frontend=frontend,
            clock_period=clock_period,
            input_slew=input_slew,
            output_load=output_load,
            timeout_seconds=self.timeout_seconds,
        )

    def verify_equivalence(
        self,
        rtl: str | Path | list[str | Path] | tuple[str | Path, ...],
        top: str,
        mapping_liberty: str | Path,
        mapped_netlist: str | Path,
        out: str | Path,
        frontend: str = "slang",
    ) -> dict:
        target = Path(out).expanduser().resolve()
        if target == self.workspace_root or self.workspace_root not in target.parents:
            raise ValueError("Formal output must be under the configured XAI workspace")
        return run_equivalence(
            rtl=rtl,
            top=top,
            mapping_liberty=mapping_liberty,
            mapped_netlist=mapped_netlist,
            out=target,
            frontend=frontend,
            timeout_seconds=self.timeout_seconds,
        )

    def run_mcmm(
        self,
        rtl: str | Path | list[str | Path] | tuple[str | Path, ...],
        top: str,
        mapping_liberty: str | Path,
        backend: str,
        scenarios: str | Path,
        out: str | Path,
        frontend: str = "slang",
        mapping_workers: int = 4,
        timing_workers: int = 1,
    ) -> dict:
        target = Path(out).expanduser().resolve()
        if target == self.workspace_root or self.workspace_root not in target.parents:
            raise ValueError("MMMC output must be under the configured XAI workspace")
        if backend not in {"xabc", "stock-abc"}:
            raise ValueError("MMMC backend must be xabc or stock-abc")
        scenario_file = Path(scenarios).expanduser().resolve()
        if not scenario_file.is_file():
            raise FileNotFoundError(f"MMMC scenario file does not exist: {scenario_file}")
        configured_sources = rtl if isinstance(rtl, (list, tuple)) else [rtl]
        sources = [Path(source).expanduser().resolve() for source in configured_sources]
        if not sources:
            raise ValueError("At least one RTL source file is required")
        for source in sources:
            if not source.is_file():
                raise FileNotFoundError(f"RTL source does not exist: {source}")
        return manager.run_manager(
            config_path=scenario_file,
            rtl=sources[0] if len(sources) == 1 else sources,
            top=top,
            out=target,
            frontend=frontend,
            mapping_liberty_override=Path(mapping_liberty).expanduser().resolve(),
            backend_override=backend,
            mapping_workers_override=mapping_workers,
            max_workers_override=timing_workers,
            timeout_seconds=self.timeout_seconds,
        )
