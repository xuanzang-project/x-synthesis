from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from orchestration.flow_manager import tool_config

from .models import IDENTIFIER


def _quoted(path: Path) -> str:
    return '"' + str(path).replace("\\", "\\\\").replace('"', '\\"') + '"'


def analyze_rtl(
    rtl_files: list[str | Path],
    top_module: str,
    frontend: str = "slang",
    timeout_seconds: int = 120,
    output_root: str | Path | None = None,
) -> dict:
    if not IDENTIFIER.fullmatch(top_module):
        raise ValueError("Invalid top-module identifier")
    if frontend not in {"slang", "verilog"}:
        raise ValueError("frontend must be slang or verilog")
    sources = [Path(source).expanduser().resolve(strict=True) for source in rtl_files]
    if not sources or any(not source.is_file() for source in sources):
        raise ValueError("RTL sources must be existing files")
    if any(source.stat().st_size > 64 * 1024 * 1024 for source in sources):
        raise ValueError("RTL file exceeds the 64 MiB analysis safety limit")
    yosys = tool_config.resolve_tool("yosys")
    if not yosys:
        raise RuntimeError("Yosys not found; architecture analysis was not run")
    root = Path(output_root or Path.cwd() / "build/xai/studio/analysis").expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="rtl-", dir=root) as temporary:
        workspace = Path(temporary)
        json_path = workspace / "design.json"
        if frontend == "slang":
            plugin = os.environ.get("YOSYS_SLANG_PLUGIN")
            plugin_name = str(Path(plugin).resolve()) if plugin else "slang"
            if any(character.isspace() for character in (*map(str, sources), plugin_name)):
                raise ValueError("Yosys-Slang does not accept paths containing whitespace")
            read = (
                f"plugin -i {plugin_name}; read_slang "
                f"{' '.join(map(str, sources))} --top {top_module}; "
            )
        else:
            reads = []
            for source in sources:
                sv_flag = "-sv " if source.suffix.lower() == ".sv" else ""
                reads.append(f"read_verilog {sv_flag}{_quoted(source)}")
            read = "; ".join(reads) + "; "
        script = (
            f"{read}hierarchy -check -top {top_module}; proc; "
            f"write_json {_quoted(json_path)}"
        )
        try:
            process = subprocess.run(
                [yosys, "-Q", "-p", script],
                cwd=workspace,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                timeout=timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise RuntimeError(
                f"Yosys RTL analysis exceeded {timeout_seconds} seconds"
            ) from error
        if process.returncode:
            tail = "\n".join(process.stdout.splitlines()[-30:])
            raise RuntimeError(f"Yosys RTL analysis failed:\n{tail}")
        if not json_path.is_file():
            raise RuntimeError("Yosys completed without producing its JSON design")
        design = json.loads(json_path.read_text(encoding="utf-8"))
    modules = design.get("modules", {})
    if top_module not in modules:
        raise ValueError(f"Elaborated design does not contain top module {top_module!r}")
    module_names = set(modules)
    hierarchy = []
    module_details = []
    for module_name, module in sorted(modules.items()):
        cells = module.get("cells", {})
        dependencies = sorted(
            {cell.get("type") for cell in cells.values() if cell.get("type") in module_names}
        )
        hierarchy.extend(
            {"parent": module_name, "child": child} for child in dependencies
        )
        ports = [
            {
                "name": name,
                "direction": port.get("direction"),
                "width": len(port.get("bits", [])),
            }
            for name, port in sorted(module.get("ports", {}).items())
        ]
        port_candidates = [
            port["name"]
            for port in ports
            if port["direction"] == "input"
            and re.search(r"(^|_)(clk|clock|reset|rst|rstn|resetn)(_|$)", port["name"], re.I)
        ]
        type_counts: dict[str, int] = {}
        for cell in cells.values():
            cell_type = cell.get("type", "unknown")
            type_counts[cell_type] = type_counts.get(cell_type, 0) + 1
        module_details.append(
            {
                "name": module_name,
                "ports": ports,
                "dependencies": dependencies,
                "cell_count": len(cells),
                "cell_type_counts": dict(sorted(type_counts.items())),
                "clock_reset_name_candidates": port_candidates,
            }
        )
    top = modules[top_module]
    top_cells = top.get("cells", {})
    top_counts: dict[str, int] = {}
    for cell in top_cells.values():
        cell_type = cell.get("type", "unknown")
        top_counts[cell_type] = top_counts.get(cell_type, 0) + 1
    sequential = sum(
        count for kind, count in top_counts.items()
        if re.search(r"(?:dff|flip.?flop|latch|\$sr)", kind, re.I)
    )
    memories = sum(count for kind, count in top_counts.items() if "mem" in kind.lower())
    arithmetic = {
        kind: count
        for kind, count in sorted(top_counts.items())
        if re.search(r"(?:add|sub|mul|div|mod|alu)", kind, re.I)
    }
    return {
        "status": "analyzed",
        "method": "Yosys elaboration and process lowering",
        "top_module": top_module,
        "source_files": [str(path) for path in sources],
        "module_count": len(module_details),
        "modules": module_details,
        "hierarchy_edges": hierarchy,
        "top_level_ports": module_details[
            next(index for index, item in enumerate(module_details) if item["name"] == top_module)
        ]["ports"],
        "top_cell_type_counts": dict(sorted(top_counts.items())),
        "estimated_structures": {
            "sequential_cell_count": sequential,
            "memory_cell_count": memories,
            "arithmetic_cell_counts": arithmetic,
            "logic_cell_count": len(top_cells),
        },
        "limitations": [
            "Clock/reset names are naming-based candidates, not verified clock-domain analysis.",
            "Cell counts are structural estimates from the elaborated Yosys design, not physical PPA.",
            "Architecture intent and behavioral correctness cannot be inferred from these counts.",
        ],
    }
