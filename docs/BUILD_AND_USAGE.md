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
mapping support. `WORKERS=N` is passed to the XABC `-j N` option; its default
is four workers and can be overridden. The separate
`stock-abc` backend is the mapper integrated with Yosys.

The root Makefile generates the default single-view smoke Liberty under `build/fixtures/`. Pass actual PDK libraries when analyzing production designs. Outputs, command logs, netlists, statistics, and `report.json` are under `build/results/<top>/`.

### Comparing mapping Liberty files

Use `synthesis-sweep` to run the same RTL and timing view against any number
of candidate mapping Liberty files:

```sh
make synthesis-sweep \
  RTL=examples/alu8.v TOP=alu8 \
  MAP_LIBERTIES="path/to/fast.lib path/to/area_optimized.lib" \
  LIBERTY=path/to/timing.lib BACKEND=xabc WORKERS=4
```

Each library is mapped in an isolated run directory; one mapping result is
never used as the input to another. `LIBERTY` remains the timing view used to
validate mapped cells and run XSTA. By default, the final
`liberty_sweep.csv` is written to
`build/results/<top>-sweep/liberty_sweep.csv`. Set `SWEEP_OUT` or `SWEEP_CSV`
to change the output directory or CSV path. Failed library runs are recorded
as failed rows, the remaining libraries are still processed, and the command
returns a failure status after writing the CSV.

The CSV includes the mapping-library identity and hash, backend, worker count,
mapped cell count and cell-type breakdown, Liberty area, pre-layout delay and
slack, available violation/power fields, runtimes, the per-run JSON report
path, and any error. Unavailable metrics are left blank. With
`BACKEND=compare`, there is one row per mapper (`stock-abc` and `xabc`) for
each input Liberty.

The command-line interface also accepts repeated `--map-liberty` options:

```sh
python3 orchestration/flow_manager/flow.py sweep \
  --rtl examples/alu8.v --top alu8 \
  --map-liberty path/to/fast.lib \
  --map-liberty path/to/area_optimized.lib \
  --liberty path/to/timing.lib --backend xabc --workers 4 \
  --out build/results/alu8-sweep
```

## Explainable optimization (XAI)

XAI analyzes synthesis JSON, Liberty-sweep CSV, MMMC, and supported XSTA text
reports. It can also run isolated baseline and candidate experiments using
XABC or stock ABC and one or more mapping Liberty files. The deterministic
advisor proposes only allowed backend/library comparisons; optional DeepSeek
recommendations are hypotheses and never execute commands or replace measured
results. XABC uses four workers by default; set `--workers N` to change it.

Run the built-in smoke flow:

```sh
make xai-status
make xai-baseline
make xai-optimize
```

Or configure the design, objective, and candidate libraries directly:

```sh
python3 -m xai optimize \
  --rtl path/to/design.sv --top design \
  --map-liberty pdk/fast.lib \
  --map-liberty pdk/low_area.lib \
  --liberty pdk/timing.lib \
  --backend xabc --backend stock-abc \
  --objective balanced --max-experiments 4 --workers 4 \
  --database build/xai/experiments.sqlite \
  --workspace build/xai/workspaces \
  --output build/xai/optimization.json
```

Objectives are `timing`, `area`, `balanced`, and `mcmm`; optional
`--max-area` and `--max-delay` values impose feasibility limits. For MMMC,
provide `--objective mcmm --scenario-config orchestration/corner_manager/scenarios.json`.
The common implementation is mapped once per experiment and evaluated against
the configured timing scenarios. `--max-parallel-jobs` controls concurrent
experiments, `--max-experiments` bounds the search, `--stagnation-limit`
controls early stopping, and `--timeout` bounds each flow-tool invocation.

Each run gets an isolated workspace. SQLite stores append-only experiment
events and final results; JSON output reports measured metrics, metric
provenance, formal status, baseline deltas, feasibility, selected objective
best, and the Pareto frontier. Use `python3 -m xai experiments list`,
`python3 -m xai experiments show EXPERIMENT_ID`, and
`python3 -m xai report --design design` to inspect history. `xai analyze
--report PATH` analyzes an existing JSON, CSV, or supported timing text file.

The optional OpenAI-compatible DeepSeek client reads `DEEPSEEK_API_KEY`,
`DEEPSEEK_BASE_URL`, `DEEPSEEK_MODEL`, and `DEEPSEEK_TIMEOUT` from the
environment. Without a key, optimization uses deterministic offline advice.
API responses are schema-validated and restricted to the same allowlisted
comparison strategies. No live API call is required for local flows.

Formal equivalence currently validates combinational RTL against the mapped
netlist using Yosys equivalence commands and Liberty Boolean models. Sequential
designs are rejected because reset/initial-state assumptions are not
configured; supporting them requires a separate proof setup. Area is in
Liberty units; XSTA timing is pre-layout and is not signoff analysis. Power
and unsupported report metrics remain unavailable.
See the [XAI tutorial](./XAI_TUTORIAL.md) for a step-by-step flow.

## XAI Studio local web application

Install the optional API/UI dependencies and start the local-only service:

```sh
python3 -m pip install -r requirements-xai-studio.txt
make xai-studio
```

Open `http://127.0.0.1:8765`. OpenAPI documentation is available at
`http://127.0.0.1:8765/docs`. The service binds to loopback only; do not expose
this unauthenticated local engineering API to an untrusted network.

The Studio exposes project registration, read-only PDK scanning, Yosys-based
structural RTL analysis, constraints validation, tool/resource status,
explainable flow plans, explicit plan approval, cancellable asynchronous XAI
jobs, logs, experiment history, and JSON/CSV reports. Project and PDK/job
metadata use a separate SQLite store at `build/xai/studio/studio.sqlite`;
existing XAI experiment history remains in its existing database. Override
the Studio database and workspace with `XAI_STUDIO_DATABASE` and
`XAI_STUDIO_WORKSPACE`.

Projects can register multiple Verilog/SystemVerilog files and specify the
top module to synthesize. The existing frontend and mapping backends are used,
with only the existing XSTA constraint subset supported. PDK discovery is an
inventory rather than proof of technology compatibility. Physical
implementation, full SDC, power signoff, routing, post-route STA, DRC, and
LVS remain unavailable.
See the [Studio architecture assessment](./XAI_STUDIO_ASSESSMENT.md).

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
