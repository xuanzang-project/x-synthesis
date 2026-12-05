from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

from orchestration.flow_manager.liberty import load_liberty


RESOURCE_TYPES = {
    ".lib": "liberty",
    ".liberty": "liberty",
    ".lef": "lef",
    ".gds": "gds",
    ".gdsii": "gds",
    ".v": "verilog_model",
    ".sv": "systemverilog_model",
    ".spi": "spice_model",
    ".sp": "spice_model",
    ".cdl": "spice_model",
    ".tf": "technology_file",
    ".tech": "technology_file",
    ".map": "technology_file",
}
MAX_SCAN_FILES = 10000
MAX_SCAN_ENTRIES = 200000
MAX_HASH_BYTES = 512 * 1024 * 1024
MAX_LIBERTY_PARSE_BYTES = 128 * 1024 * 1024


def _sha256(path: Path) -> tuple[str | None, str]:
    try:
        size = path.stat().st_size
        if size > MAX_HASH_BYTES:
            return None, "file_exceeds_hash_limit"
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        return digest.hexdigest(), "hashed"
    except OSError as error:
        return None, f"unreadable:{type(error).__name__}"


def _classify_liberty(path: Path) -> dict:
    try:
        if path.stat().st_size > MAX_LIBERTY_PARSE_BYTES:
            return {
                "parse_status": "skipped",
                "parse_error": "Liberty file exceeds the 128 MiB parser safety limit",
                "compatibility_status": "unverified",
                "mapping_candidate": False,
                "timing_candidate": False,
            }
        view = load_liberty(path)
        cells = list(view.cells.values())
        combinational = [cell for cell in cells if cell.functions]
        sequential_hint = bool(
            re.search(r"\b(?:ff|latch)\s*\(", path.read_text(encoding="utf-8", errors="replace"), re.I)
        )
        return {
            "parse_status": "parsed",
            "library_name": view.name,
            "cell_count": len(cells),
            "combinational_function_cell_count": len(combinational),
            "cells_with_area_count": sum(cell.area is not None for cell in cells),
            "sequential_cell_hint": sequential_hint,
            "operating_conditions": view.operating_conditions,
            "compatibility_status": "unverified",
            "mapping_candidate": bool(combinational),
            "timing_candidate": bool(cells),
        }
    except (OSError, UnicodeError, ValueError, RecursionError) as error:
        return {
            "parse_status": "invalid",
            "parse_error": str(error),
            "compatibility_status": "unverified",
            "mapping_candidate": False,
            "timing_candidate": False,
        }


def scan_pdk(name: str, root: str | Path) -> dict:
    source = Path(root).expanduser().resolve(strict=True)
    if not source.is_dir():
        raise ValueError("PDK root must be a directory")
    resources = []
    errors = []
    seen = 0
    entries = 0
    corners = []
    io_libraries = []
    macros = []
    for current, directories, filenames in os.walk(source, followlinks=False):
        directories[:] = sorted(
            directory
            for directory in directories
            if not (Path(current) / directory).is_symlink()
        )
        for filename in sorted(filenames):
            entries += 1
            if entries > MAX_SCAN_ENTRIES:
                errors.append(f"Scan stopped at the {MAX_SCAN_ENTRIES}-entry traversal limit.")
                break
            path = Path(current) / filename
            if path.suffix.lower() not in RESOURCE_TYPES:
                continue
            seen += 1
            if seen > MAX_SCAN_FILES:
                errors.append(f"Scan stopped at the {MAX_SCAN_FILES}-resource safety limit.")
                break
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                size = path.stat().st_size
                sha256, hash_status = _sha256(path)
                item = {
                    "path": str(path.resolve()),
                    "relative_path": str(path.relative_to(source)),
                    "resource_type": RESOURCE_TYPES[path.suffix.lower()],
                    "size_bytes": size,
                    "sha256": sha256,
                    "hash_status": hash_status,
                    "read_only": True,
                }
                lowered = str(path).lower()
                if item["resource_type"] == "lef":
                    item["technology_lef_hint"] = "techlef" in path.name.lower() or "tech" in path.name.lower()
                    item["physical_library_hint"] = any(token in lowered for token in ("lef", "stdcell"))
                if item["resource_type"] == "liberty" and hash_status == "hashed":
                    item.update(_classify_liberty(path))
                    if item.get("parse_status") == "parsed":
                        for condition, metadata in item["operating_conditions"].items():
                            corners.append(
                                {
                                    "library": item["library_name"],
                                    "file": item["relative_path"],
                                    "operating_condition": condition,
                                    "process": metadata.get("process"),
                                    "voltage": metadata.get("voltage"),
                                    "temperature": metadata.get("temperature"),
                                    "compatibility_status": "unverified",
                                }
                            )
                if any(marker in str(path).lower() for marker in ("macro", "memory", "/sram", "/rom")):
                    macros.append(item)
                if "io" in str(path).lower() or "pad" in str(path).lower():
                    io_libraries.append(item)
                resources.append(item)
            except OSError as error:
                errors.append(f"{path}: {type(error).__name__}")
        if seen > MAX_SCAN_FILES or entries > MAX_SCAN_ENTRIES:
            break
    counts = {}
    for resource in resources:
        kind = resource["resource_type"]
        counts[kind] = counts.get(kind, 0) + 1
    return {
        "name": name,
        "root": str(source),
        "libraries": [item for item in resources if item["resource_type"] == "liberty"],
        "timing_corners": corners,
        "technology_files": [
            item for item in resources
            if item["resource_type"] == "technology_file"
            or item.get("technology_lef_hint")
        ],
        "physical_libraries": [
            item for item in resources
            if item["resource_type"] in {"lef", "gds", "gdsii"}
        ],
        "io_libraries": io_libraries,
        "macros": macros,
        "resources": resources,
        "resource_count": len(resources),
        "resource_counts_by_type": counts,
        "scan_errors": errors,
        "validation_status": "inventory_only",
        "compatibility_note": (
            "Resource discovery and Liberty parsing do not prove mapping/timing "
            "compatibility. Verify exact cells and corner semantics in the selected flow."
        ),
    }
