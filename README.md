# Xuanzang Synthesis Suite v0.1

Xuanzang is a modular synthesis, timing-analysis, and verification environment. The root Makefile and orchestration scripts integrate the existing component repositories without rewriting their internals or updating their Git checkouts.

**XABC is Xuanzang's patched version of ABC with multi-CPU technology-mapping support.** Set `WORKERS=N` on the root synthesis command to pass its `-j N` worker count; the default is 4. Stock ABC remains available separately as the Yosys baseline backend.

## Installation

```sh
make help
make check-deps
make build-yosys
make build-slang
make build-xabc
make build-xsta
```

The root `make build` target builds the synthesis tools and verification tools.
Build and install outputs are isolated in `build/` and `build/install/`.
Set `JOBS=N` to configure parallel compilation. See
[docs/BUILD_AND_USAGE.md](./docs/BUILD_AND_USAGE.md) for all prerequisites,
source-build details, and runtime executable overrides.

## Quick start

```sh
make test
make synthesis
make synthesis-sweep MAP_LIBERTIES="lib/fast.lib lib/small.lib"
make xai-optimize
make xai-studio
make mcmm
make verify
make report
```

`make synthesis-sweep` maps the design independently with each supplied
mapping Liberty and writes a consolidated CSV report to
`build/results/<top>-sweep/liberty_sweep.csv` by default. See the
[Liberty sweep tutorial](./docs/TUTORIAL.md) for options and report details.
`make xai-optimize` runs the explainable optimization flow, compares allowed
backends and mapping libraries, verifies candidate netlists, and stores its
structured report and experiment history under `build/xai/`. See the
[XAI tutorial](./docs/XAI_TUTORIAL.md) for objectives, constraints, and CLI
examples.
`make xai-studio` starts the local browser application at
`http://127.0.0.1:8765`; install its optional web dependencies first with
`python3 -m pip install -r requirements-xai-studio.txt`. The Studio increment
provides a project/PDK inventory, multi-file Verilog/SystemVerilog projects
with an explicitly selected top module, RTL analysis, constraint validation,
approval-gated flow planning, asynchronous optimization jobs, and reports.
See the [Studio assessment](./docs/XAI_STUDIO_ASSESSMENT.md) for architecture
and explicit current limitations.

Runtime tools can be found on `PATH`, in the root-local `build/install/bin`, or configured with `YOSYS`, `VERILATOR`, `SBY`, `XABC`, and `XSTA` (also accepted with the `XUANZANG_` prefix). `YOSYS_SLANG_PLUGIN` may point to a specific Slang plugin. Dependency pins and requirements are recorded in [config/dependencies.json](./config/dependencies.json).

The default synthesis and MMMC examples use generated **synthetic smoke-test Liberty files** and a test mapping library from the Yosys source tree. They validate tool wiring only; they are not a PDK, signoff library, or physical-area reference. For a real design, provide characterized mapping and timing Liberty files:

```sh
make synthesis RTL=path/to/design.sv TOP=design \
  MAP_LIBERTY=path/to/mapping.lib LIBERTY=path/to/timing.lib \
  BACKEND=xabc WORKERS=4
```

`BACKEND=xabc` uses Xuanzang's multi-CPU ABC mapping implementation.
`WORKERS=4` requests four mapper workers. Use `BACKEND=stock-abc` to select
the Yosys-provided baseline or `BACKEND=compare` to run the two mappers
independently against the same pre-map BLIF; one mapper's output is never fed
into the other.

MMMC is common-implementation only. Configure one `mapping.corner` and
`mapping.backend` in `orchestration/corner_manager/scenarios.json`; Xuanzang
maps once and evaluates that same mapped netlist across all configured
timing views and modes. The mapping corner may specify a `mapping_liberty`;
each timing corner supplies its own Liberty view.

See [docs/BUILD_AND_USAGE.md](./docs/BUILD_AND_USAGE.md) for build, verification, report, and MMMC instructions, [docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md) for component boundaries and current limitations, and [docs/DEPENDENCY_AND_COMPATIBILITY.md](./docs/DEPENDENCY_AND_COMPATIBILITY.md) for the inspected pins and actual validation results.
