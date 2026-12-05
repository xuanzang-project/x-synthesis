from __future__ import annotations

import os
import re
import sys
from pathlib import Path

FLOW_MANAGER = Path(__file__).resolve().parents[2] / "orchestration/flow_manager"
sys.path.insert(0, str(FLOW_MANAGER))
import flow
import tool_config

ROOT = Path(__file__).resolve().parents[2]
TOP_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _quoted(path: str | Path) -> str:
    return '"' + str(path).replace("\\", "\\\\").replace('"', '\\"') + '"'


def run_equivalence(
    rtl: str | Path,
    top: str,
    mapping_liberty: str | Path,
    mapped_netlist: str | Path,
    out: str | Path,
    frontend: str = "slang",
    timeout_seconds: int = 3600,
) -> dict:
    rtl_path = Path(rtl).expanduser().resolve()
    liberty_path = Path(mapping_liberty).expanduser().resolve()
    netlist_path = Path(mapped_netlist).expanduser().resolve()
    output = Path(out).expanduser().resolve()
    for label, path in (
        ("RTL source", rtl_path),
        ("mapping Liberty", liberty_path),
        ("mapped netlist", netlist_path),
    ):
        if not path.is_file():
            raise FileNotFoundError(f"{label} does not exist: {path}")
    if not TOP_RE.fullmatch(top):
        raise ValueError("Invalid top-module identifier")
    if timeout_seconds < 1:
        raise ValueError("timeout_seconds must be positive")
    if frontend == "slang":
        plugin = os.environ.get("YOSYS_SLANG_PLUGIN")
        plugin_name = str(Path(plugin).resolve()) if plugin else "slang"
        if any(character.isspace() for character in (str(rtl_path), plugin_name)):
            raise ValueError("Yosys-Slang does not accept paths containing whitespace")
        read_rtl = f"plugin -i {plugin_name}; read_slang {rtl_path} --top {top}; "
    elif frontend == "verilog":
        sv_flag = "-sv " if rtl_path.suffix.lower() == ".sv" else ""
        read_rtl = f"read_verilog {sv_flag}{_quoted(rtl_path)}; "
    else:
        raise ValueError(f"Unknown frontend: {frontend}")
    script = (
        f"{read_rtl}hierarchy -check -top {top}; "
        "proc; flatten; "
        "select -assert-none t:$dff t:$adff t:$sdff t:$dffe t:$adffe "
        "t:$sdffe t:$aldff t:$aldffe t:$dlatch t:$adlatch t:$sr; "
        "opt; techmap; opt; splitnets -ports; "
        f"rename {top} gold; "
        f"read_json {_quoted(netlist_path)}; "
        f"read_liberty -overwrite {_quoted(liberty_path)}; "
        f"rename {top} gate; "
        "equiv_make gold gate equiv; "
        "hierarchy -top equiv; flatten; techmap; opt; "
        "equiv_simple; equiv_induct -seq 4; equiv_status -assert"
    )
    yosys = tool_config.resolve_tool("yosys")
    if not yosys:
        raise RuntimeError("Yosys not found; set YOSYS or XUANZANG_YOSYS.")
    output.mkdir(parents=True, exist_ok=True)
    log = output / "equivalence.log"
    elapsed = flow._run_logged(
        [yosys, "-Q", "-p", script],
        ROOT,
        log,
        timeout_seconds,
    )
    text = log.read_text(encoding="utf-8", errors="replace")
    if not re.search(r"Of those cells \d+ are proven and 0 are unproven", text):
        raise RuntimeError(f"Yosys did not report all equivalence points proven; see {log}")
    return {
        "status": "passed",
        "method": "Yosys equiv_make/equiv_simple/equiv_induct",
        "scope": "RTL source versus mapped gate netlist using Liberty Boolean models",
        "runtime_seconds": elapsed,
        "log": str(log),
    }
