# Build and usage

## Prerequisites and dependency policy

See [config/dependencies.json](../config/dependencies.json) for the recorded requirements, upstream URLs, pinned component revisions, and the explicit unknown provenance of the local XABC/XSTA directories. `make check-deps` reports missing tools, checks compiler/tool minimums, discovers runtime executables, and verifies that Yosys exposes `read_slang`.

The root `build` target configures component builds in `build/` and installs them under `build/install/`. The source checkouts are never automatically fetched or updated. Build dependencies include CMake 3.20+, GCC 11+ or Clang 17+, C++20 support, Bison 3.6+, Flex 2.6+, GNU Make, Autoconf for Verilator, Python 3.9+, and Python `click` for the SymbiYosys source runtime.

```sh
make build-yosys
make build-slang
make build-xabc
make build-xsta
make build-verification
```

Use `JOBS=N` to configure the parallel build limit. Run the CMake configure/build/install targets to validate source builds and local installation. Existing runtime binaries alone do not prove that source builds pass.

## Synthesis

```sh
make synthesis \
  RTL=examples/alu8.v TOP=alu8 \
  MAP_LIBERTY=synthesis/yosys/tests/abc_new/openroad/cm_test_cells.lib \
  LIBERTY=build/fixtures/minimal_timing.lib \
  BACKEND=xabc
```

`MAP_LIBERTY` is read by the selected mapper. `LIBERTY` is the timing view supplied to XSTA and used to validate mapped cells. Supported backends are `xabc`, `stock-abc`, and `compare`; `FRONTEND` accepts `slang` or `verilog`, and `WORKERS` limits XABC mapper workers.

XABC is Xuanzang's patched ABC implementation with multi-CPU/multithreaded
mapping support. `WORKERS=N` is passed to the XABC `-j N` option. The separate
`stock-abc` backend is the mapper integrated with Yosys.

The root Makefile generates the default single-view smoke Liberty under `build/fixtures/`. Pass actual PDK libraries when analyzing production designs. Outputs, command logs, netlists, statistics, and `report.json` are under `build/results/<top>/`.

## Verification

```sh
make lint
make simulate
make formal
make verify
```

`make verify` runs all three checks. The formal target runs the bundled ALU properties with SymbiYosys, `smtbmc`, and Boolector; only an actual SBY `PASS` is reported as passed. Logs and `verification.json` are written under `build/results/`.

## MMMC configuration and execution

The checked-in [scenarios.json](../orchestration/corner_manager/scenarios.json) is a runnable synthetic SS/TT/FF smoke configuration. `make mcmm` generates one timing Liberty view per PVT corner under `build/fixtures/`, synthesizes and maps once using the configured mapping corner/backend, and runs all mode/corner timing scenarios against that same mapped implementation. Replace these generated smoke libraries, metadata, mapping library, and constraints with characterized technology data for real use.

Relative Liberty and SDC paths in the scenario file resolve from the scenario file's directory. `${BUILD_DIR}` is substituted with the selected root build directory, allowing `BUILD_DIR` overrides. A corner has this shape:

```json
{
  "process": 1.0,
  "voltage": 1.0,
  "temperature": 25,
  "liberty": "${BUILD_DIR}/fixtures/tt.lib",
  "mapping_liberty": "../../synthesis/yosys/tests/abc_new/openroad/cm_test_cells.lib"
}
```

The top-level `mapping` object selects one corner and a single backend (`xabc` or `stock-abc`). It uses that corner's `mapping_liberty` when present, otherwise its timing Liberty. Modes point to SDC files. Scenarios combine a mode and timing corner with a stable ID. `max_workers` bounds concurrent timing analyses; `mapping_workers` controls XABC workers for the one mapping job.

```json
"mapping": {
  "corner": "tt",
  "backend": "xabc"
}
```

```sh
make mcmm
```

There is no independent per-corner mapping mode. Reports are written to `build/results/mcmm/mcmm_report.json`; each scenario names the same mapped-netlist path and hash. A run fails explicitly if any scenario fails or a Liberty view is inconsistent with the mapped cells.

## Aggregation and cleanup

```sh
make report
```

This collects `report.json`, `mcmm_report.json`, and `verification.json` files below `build/results/` into `build/report.json`. It preserves each source payload and reports malformed or failed results.

```sh
make clean
```

Only the root `build/` directory is removed; component source files and nested Git histories are untouched.
