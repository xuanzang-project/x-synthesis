# Dependency and compatibility report

## Repository pins and provenance

These are the inspected component `HEAD` revisions recorded in [dependencies.json](../config/dependencies.json). The root project does not automatically fetch or update them.

| Component | Upstream | Recorded revision | Provenance |
|---|---|---|---|
| Yosys | `https://github.com/YosysHQ/yosys.git` | `ba4429026e6a623d46abfa23c54c9724ece99443` | Nested Git checkout |
| Yosys-Slang | `https://github.com/povik/yosys-slang.git` | `35b689f58d20de64b2ea5a933e1f48d1383de104` | Nested Git checkout |
| XABC | `https://github.com/xuanzang-project/xabc.git` | `6f2fde1c8bcc2bca9f92d759f447c60a1ce97342` | Nested checkout; local HEAD matches upstream `main` |
| XSTA | `https://github.com/xuanzang-project/xsta.git` | Source snapshot `5b3a0a1dbba7ff467e76d247d8dfc665f89e9fb9` | Source was copied into this repository; verified equivalent to upstream at that revision except for the local README title |
| SymbiYosys | `https://github.com/YosysHQ/sby.git` | `b21f778333efc1e7c33fe22b56d43f87e4f759d4` | Nested Git checkout |
| Verilator | `https://github.com/verilator/verilator.git` | `8af2538708a952d936525f669cc5d6d893a84048` | Nested Git checkout |

XSTA is tracked as ordinary source in this repository rather than as a Git
submodule: it was copied from upstream, and a tree comparison against
`5b3a0a1dbba7ff467e76d247d8dfc665f89e9fb9` found the source files identical
apart from the local README title. Its source snapshot is recorded separately
from the four actual nested Git checkouts. Binary hashes and discovered
versions are recorded in run reports where possible.

## Compatibility checks performed

- Yosys-Slang's documented compatibility range is Yosys 0.59–0.71. The locally built Yosys 0.71+205 and locally built Slang plugin configured, installed, loaded, exposed `read_slang`, and parsed the ALU RTL successfully.
- XABC accepted the tested `-s -j <workers> -c <commands>` interface and independently mapped Yosys pre-map BLIF through `read_blif`, `read_lib`, `strash`, `map`, and `write_blif`.
- The stock Yosys ABC flow mapped the same pre-map BLIF using the upstream Yosys Liberty fixture. Comparison tests verify both backend outputs derive from a shared pre-map input and remain in separate directories.
- XSTA accepted mapped Yosys JSON, Liberty, `--clock-period`, `--input-slew`, `--output-load`, and `--report`. The integration validates mapped cell names, pin directions, output functions, and area consistency between mapping and timing views.
- XSTA does not consume Verilog or full SDC. The adapter rejects SDC commands outside the documented subset and labels timing as pre-layout.
- XABC creates `.genlib` and `.super` sidecars beside its Liberty input; the runner copies that input into each isolated mapper directory. No XABC mapping internals were changed.

## Runtime smoke-test environment

The first runtime smoke tests used the OSS CAD Suite and existing XABC/XSTA
executables. After the CMake installation, end-to-end flows and integration
tests also used the root-local Yosys, Slang plugin, XABC, and XSTA installation:

| Tool | Discovered runtime |
|---|---|
| Yosys | Locally built/installed `0.71+205` |
| Yosys-Slang | Locally built/installed plugin; `read_slang` confirmed |
| XABC | Locally built/installed; Berkeley ABC `1.01` banner |
| XSTA | Locally built/installed; no version banner exposed |
| Verilator | OSS CAD Suite `5.055 devel` |
| SymbiYosys | OSS CAD Suite `0.71-7` |
| Boolector | Available; bundled formal proof completed with `PASS` |

`make check-deps` passed. `make build-yosys build-slang build-xabc build-xsta
JOBS=4` completed successfully, including CMake configure, compilation, and
installation under `build/install/`. The installed Yosys-Slang plugin loaded
and parsed the ALU RTL. The 11 integration tests passed with the installed
Yosys/XABC/XSTA, including both standalone mapping backends and common-only
MMMC with multiple modes and corners sharing one mapped netlist. `make
synthesis`, `make mcmm`, `make verify`, and `make report` also passed against
the installed synthesis/timing binaries. Verilator/SymbiYosys were runtime
tools from OSS CAD Suite; their source build was not part of this CMake test.

## Source-build prerequisites and result

The current environment provides CMake 3.31.8, GCC/G++ 14.4.1 with C++20
support, Python 3.12.15, GNU Make 4.4.1, Bison 3.8.2, Flex 2.6.4, Autoconf
2.71, and Python `click`. All prerequisites reported by `make check-deps` are
present. The CMake configure/build/install validation for Yosys, Yosys-Slang,
XABC, and XSTA passed in the isolated root `build/` tree.

`click` is imported by the SymbiYosys source runtime. The available OSS CAD
Suite `sby` launcher supplies its own runtime; its formal proof completed with
`PASS`.
