# Xuanzang Synthesis Suite Agent Guide

This file is the repository-wide agent guide for X-Synthesis. Keep commands and
tool behavior aligned with the root `Makefile`; see `README.md` and
`docs/BUILD_AND_USAGE.md` for user-facing details.

## Project and architecture

- Yosys elaborates and synthesizes RTL. Yosys-Slang provides `read_slang`.
- **XABC is Xuanzang's patched ABC version with multi-CPU/multithreaded
  technology-mapping support.** The supported worker flag is `-j N`; the root
  synthesis flow exposes it as `WORKERS=N`. Do not describe XABC as stock ABC.
- `stock-abc` is the separate Yosys-provided baseline mapper. The `compare`
  backend runs stock ABC and XABC independently against the same unmapped
  synthesized input; never feed one mapper's result into the other.
- MMMC is common-implementation only: map once using `mapping` in
  `orchestration/corner_manager/scenarios.json`, then analyze that same mapped
  netlist against each timing corner and mode. Do not introduce per-corner
  synthesis/mapping.
- XSTA consumes mapped Yosys JSON, Liberty, and the supported constraint
  subset. Label its result pre-layout; do not claim full SDC, signoff, or
  post-route analysis.
- Verilator handles lint/simulation; SymbiYosys handles formal orchestration.
  Report formal success only after an actual proof returns `PASS`.

## Install and dependency checks

Required build tools include CMake 3.20+, a C++20 compiler (GCC 11+ or Clang
17+), Make, Bison 3.6+, Flex 2.6+, Autoconf, and Python 3.9+. The bundled
formal test uses Boolector. The SymbiYosys source runtime imports Python
`click`.

```sh
make check-deps
make build-yosys
make build-slang
make build-xabc
make build-xsta
```

`make build` builds the synthesis components and verification tools. Build
outputs and local installs go to `build/` and `build/install/`; use `JOBS=N`
to cap compilation parallelism. Builds must not fetch/update component
checkouts. `make clean` removes only the root `build/` directory.

Runtime executable overrides are `YOSYS`, `VERILATOR`, `SBY`, `XABC`, and
`XSTA` (also accepted with the `XUANZANG_` prefix). Set
`YOSYS_SLANG_PLUGIN=/path/to/slang.so` when using a non-default plugin.

## Usage and validation

```sh
make test
make synthesis RTL=examples/alu8.v TOP=alu8 BACKEND=xabc WORKERS=4
make mcmm
make lint
make simulate
make formal
make verify
make report
```

For production designs, supply characterized mapping and timing Liberty files
instead of the generated synthetic smoke fixtures:

```sh
make synthesis RTL=path/to/design.sv TOP=design \
  MAP_LIBERTY=path/to/mapping.lib LIBERTY=path/to/timing.lib \
  BACKEND=xabc WORKERS=4
```

MMMC uses one mapping Liberty/backend selected in the scenario configuration;
each corner's timing Liberty must be functionally and structurally compatible
with all mapped cells. `max_workers` limits concurrent timing analyses, while
`mapping_workers` controls XABC's CPU worker count for the single mapping
operation.

Keep generated netlists, logs, test outputs, and Python caches out of source
directories. Do not modify vendored or nested component internals unless a
specific integration defect requires it; preserve all nested repository
histories and the XSTA vendored-source arrangement.
