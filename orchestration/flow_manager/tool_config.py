#!/usr/bin/env python3
"""Discover tool executables without assuming global installation."""

from __future__ import annotations

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BUILD = Path(os.environ.get("BUILD_DIR", ROOT / "build")).resolve()
TOOLS = {
    "yosys": {
        "env": ("XUANZANG_YOSYS", "YOSYS"),
        "path": "yosys",
        "candidates": (BUILD / "install/bin/yosys",),
        "revision": "synthesis/yosys",
        "version_args": ("-V",),
    },
    "verilator": {
        "env": ("XUANZANG_VERILATOR", "VERILATOR"),
        "path": "verilator",
        "candidates": (BUILD / "install/bin/verilator",),
        "revision": "verification/verilator",
        "version_args": ("--version",),
    },
    "sby": {
        "env": ("XUANZANG_SBY", "SBY"),
        "path": "sby",
        "candidates": (BUILD / "install/bin/sby",),
        "revision": "verification/symbiyosys",
        "version_args": ("--version",),
    },
    "xabc": {
        "env": ("XUANZANG_XABC", "XABC"),
        "path": "xabc",
        "candidates": (BUILD / "install/bin/xabc", ROOT / "synthesis/xabc/xabc"),
        "revision": "synthesis/xabc",
        "version_args": ("-h",),
    },
    "xsta": {
        "env": ("XUANZANG_XSTA", "XSTA"),
        "path": "xsta",
        "candidates": (BUILD / "install/bin/xsta", ROOT / "synthesis/xsta/xsta"),
        "revision": "synthesis/xsta",
        "version_args": (),
    },
}
SYSTEM_REQUIREMENTS = {
    "cmake": ("3.20", ("--version",)),
    "make": (None, ("--version",)),
    "bison": ("3.6", ("--version",)),
    "flex": ("2.6", ("--version",)),
    "autoconf": (None, ("--version",)),
    "python3": ("3.9", ("--version",)),
}


def _absolute_executable(value: str) -> str | None:
    candidate = Path(value).expanduser()
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return str(candidate.resolve())
    return shutil.which(value)


def resolve_tool(name: str) -> str | None:
    spec = TOOLS[name]
    for variable in spec["env"]:
        override = os.environ.get(variable)
        if override:
            path = _absolute_executable(override)
            if path:
                return path
            raise RuntimeError(f"{variable} is set but is not an executable: {override}")
    for candidate in spec["candidates"]:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate.resolve())
    if name == "sby":
        path = shutil.which(spec["path"])
        if path:
            return str(Path(path).resolve())
        source_script = ROOT / "verification/symbiyosys/sbysrc/sby.py"
        if source_script.is_file():
            return str(source_script.resolve())
    else:
        path = shutil.which(spec["path"])
        if path:
            return str(Path(path).resolve())
    return None


def command_for(name: str, path: str | None = None) -> list[str]:
    path = path or resolve_tool(name)
    if not path:
        raise RuntimeError(f"{name} executable not found; set {TOOLS[name]['env'][0]} or build it")
    if name == "sby" and Path(path).suffix == ".py":
        return [sys.executable, path]
    return [path]


def _version(name: str, path: str) -> str | None:
    if not TOOLS[name]["version_args"]:
        return None
    try:
        result = subprocess.run(
            command_for(name, path) + list(TOOLS[name]["version_args"]),
            cwd=ROOT,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    for line in result.stdout.splitlines():
        cleaned = line.strip()
        if name == "xabc" and re.search(r"\bABC\s+\d", cleaned):
            return cleaned[:240]
        if cleaned and result.returncode == 0:
            return cleaned[:240]
    return None


def _file_sha256(path: str) -> str | None:
    try:
        digest = hashlib.sha256()
        with Path(path).open("rb") as source:
            for block in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(block)
        return digest.hexdigest()
    except OSError:
        return None


def _system_version(command: str, args: tuple[str, ...]) -> tuple[str | None, tuple[int, ...] | None]:
    path = shutil.which(command)
    if not path:
        return None, None
    try:
        result = subprocess.run(
            [path, *args],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return path, None
    match = re.search(r"\d+(?:\.\d+)+", result.stdout)
    version = tuple(int(part) for part in match.group().split(".")) if match else None
    return path, version


def _version_at_least(actual: tuple[int, ...], minimum: str) -> bool:
    required = tuple(int(part) for part in minimum.split("."))
    width = max(len(actual), len(required))
    return actual + (0,) * (width - len(actual)) >= required + (0,) * (width - len(required))


def _check_compiler() -> tuple[bool, str]:
    configured_cxx = os.environ.get("CXX")
    candidates = []
    if configured_cxx:
        candidates.append((configured_cxx, os.environ.get("CC"), None))
    else:
        candidates.extend(
            [
                ("g++", "gcc", "11"),
                ("clang++", "clang", "17"),
            ]
        )
    for cxx, cc, minimum in candidates:
        cxx_path, cxx_version = _system_version(cxx, ("--version",))
        cc_path, cc_version = (
            _system_version(cc, ("--version",)) if cc else (None, None)
        )
        if not cxx_path or not cxx_version:
            continue
        if minimum and not _version_at_least(cxx_version, minimum):
            continue
        if cc and (not cc_path or not cc_version or not _version_at_least(cc_version, minimum)):
            continue
        try:
            probe = subprocess.run(
                [cxx_path, "-std=c++20", "-x", "c++", "-fsyntax-only", "-"],
                input="int main() { return 0; }\n",
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if probe.returncode == 0:
            version = ".".join(str(part) for part in cxx_version)
            return True, f"{cxx_path} ({version}, C++20)"
    return False, "No supported GCC >=11 or Clang >=17 C/C++ pair with C++20 support found"


def _revision(relative: str) -> str | None:
    try:
        result = subprocess.run(
            ["git", "-C", str(ROOT / relative), "rev-parse", "HEAD"],
            cwd=ROOT,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def discover() -> dict:
    found = {}
    for name, spec in TOOLS.items():
        path = resolve_tool(name)
        found[name] = {
            "path": path,
            "version": _version(name, path) if path else None,
            "git_revision": _revision(spec["revision"]),
            "binary_sha256": _file_sha256(path) if path else None,
        }
    return found


def check_deps() -> int:
    missing = []
    print("Build prerequisites:")
    for command, (minimum, args) in SYSTEM_REQUIREMENTS.items():
        path, version = _system_version(command, args)
        if not path:
            print(f"{command}: MISSING")
            missing.append(command)
            continue
        version_text = ".".join(str(part) for part in version) if version else "unknown version"
        meets = version is not None and (minimum is None or _version_at_least(version, minimum))
        requirement = f" (>= {minimum})" if minimum else ""
        print(f"{command}: {path} ({version_text}){requirement}")
        if not meets:
            missing.append(f"{command}{requirement or ' version'}")
    compiler_ok, compiler_status = _check_compiler()
    print(f"C/C++ compiler: {compiler_status}")
    if not compiler_ok:
        missing.append("C/C++ compiler with C++20")

    tools = discover()
    print("\nTool discovery:")
    for name, info in tools.items():
        status = info["path"] or "MISSING (set executable override or build source)"
        print(f"{name}: {status}")
        if info["version"]:
            print(f"  version: {info['version']}")
        if info["binary_sha256"]:
            print(f"  binary sha256: {info['binary_sha256']}")
        if not info["path"]:
            missing.append(name)
    yosys = tools["yosys"]["path"]
    if yosys:
        if check_slang() != 0:
            missing.append("Yosys-Slang read_slang frontend")
    else:
        print("Yosys-Slang frontend: not checked (Yosys unavailable)")
    if tools["sby"]["path"] and not shutil.which("boolector"):
        print("boolector: MISSING (required by the bundled formal test)")
        missing.append("boolector")
    try:
        subprocess.run(
            [sys.executable, "-c", "import click"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        print("Python package click: MISSING (required to install SymbiYosys from source)")
        missing.append("python package click")
    if missing:
        print("\nMissing requirements: " + ", ".join(missing), file=sys.stderr)
        return 2
    return 0


def check_slang() -> int:
    yosys = resolve_tool("yosys")
    plugin = os.environ.get("YOSYS_SLANG_PLUGIN")
    if not yosys:
        print("Yosys not found; set YOSYS or XUANZANG_YOSYS.", file=sys.stderr)
        return 2
    scripts = (
        (f"plugin -i {plugin}; help read_slang",)
        if plugin
        else ("plugin -i slang; help read_slang", "help read_slang")
    )
    output = ""
    for script in scripts:
        result = subprocess.run(
            [yosys, "-Q", "-p", script],
            cwd=ROOT,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=False,
        )
        output = result.stdout
        if result.returncode == 0 and re.search(r"\bread_slang\b", output):
            print("Yosys-Slang check passed: plugin/frontend exposes read_slang.")
            return 0
    print("Yosys failed to load a Slang frontend exposing read_slang:", file=sys.stderr)
    print(output[-4000:], file=sys.stderr)
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="action", required=True)
    subparsers.add_parser("discover", help="show resolved tools and revisions")
    subparsers.add_parser("check-deps", help="check build prerequisites and tools")
    subparsers.add_parser("check-slang", help="verify plugin loading and read_slang")
    args = parser.parse_args()
    if args.action == "discover":
        print(json.dumps(discover(), indent=2))
        return 0
    if args.action == "check-deps":
        return check_deps()
    if args.action == "check-slang":
        return check_slang()
    parser.error(f"unknown action: {args.action}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
