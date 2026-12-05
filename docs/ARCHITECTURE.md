# Xuanzang architecture

## Component boundaries

| Component | Responsibility in Xuanzang |
|---|---|
| Yosys | RTL elaboration, generic synthesis, optimization, and netlist import/export |
| Yosys-Slang | SystemVerilog frontend exposed through `read_slang` |
| XABC | Xuanzang-patched ABC mapper with multi-CPU worker support; invoked from the common pre-map BLIF |
| Stock ABC | Optional baseline mapper supplied through Yosys |
| XSTA | Static timing analysis of the mapped Yosys JSON netlist and Liberty view |
| Verilator | RTL lint and testbench simulation |
| SymbiYosys | Formal proof orchestration through the bundled ALU assertion harness |
| `flow_manager` | Tool discovery, synthesis, backend selection, timing, verification, and result metadata |
| `corner_manager` | Central machine-readable corner/mode/scenario definitions and MMMC execution |
| `report_aggregator` | Collection of synthesis, MMMC, and verification JSON outputs |
| XAI | Report analysis, constrained experiment orchestration, historical evidence, and measured optimization decisions |

Component sources remain in their existing directories. The build targets configure and install into the root `build/` directory; they do not fetch, switch, or replace component repositories. `make clean` removes only that root build directory.

## Synthesis and mapping

```text
RTL --(Slang or Verilog frontend)--> Yosys synth -noabc --> pre-map BLIF
                                                               |
                                  +----------------------------+------------------+
                                  |                                               |
                             Stock ABC                                         XABC
                                  |                                               |
                                  +-- separate mapped netlists and logs ---------+
                                                                  |
                                                      Yosys JSON import/stats
                                                                  |
                                             XSTA + timing Liberty + supported constraints
```

The `compare` backend synthesizes the RTL once and launches independent mapper processes against the same immutable pre-map BLIF. Each mapper gets its own output directory. XABC receives a copy of the mapping Liberty in its run directory because its reader creates `.genlib` and `.super` sidecars beside that file.

Mapped cell names, pin directions, output Boolean functions, and area values are checked between mapping and timing libraries before timing analysis. Area is derived from the selected Liberty cell areas and is reported in Liberty units, not as physical area. Tool paths, versions where exposed, source Git revisions where available, binary hashes, input hashes, logs, and result artifacts are recorded in JSON.

## MMMC

`orchestration/corner_manager/scenarios.json` is the canonical scenario file. Each corner supplies its process, voltage, temperature, and timing Liberty. The top-level `mapping` selects exactly one corner and one mapper backend; that corner may specify a separate mapping Liberty. Each mode supplies an SDC file. Scenarios pair one mode and one timing corner with a reproducible identifier.

```sh
make mcmm
```

MMMC always elaborates and synthesizes once, maps once, and analyzes the same mapped JSON netlist against every scenario's timing view and constraints. The report records the selected mapping corner/backend and the shared netlist path/hash in every scenario. Per-scenario mapping is not supported. Timing scenarios can run concurrently with bounded `max_workers`; they do not synthesize or map independently.

The XSTA adapter currently translates only a limited globalized SDC subset:

```tcl
create_clock -period 10ns [get_ports clk]
set_input_transition 50ps [all_inputs]
set_load 2fF [all_outputs]
```

Object-specific constraints and other SDC commands are rejected rather than silently ignored. Modes such as scan, test, or low power can be configured when their libraries and constraints are supplied, subject to this XSTA constraint subset.

## Timing and reporting limits

XSTA accepts Yosys JSON, Liberty, and global command-line timing settings; it does not parse full SDC. Reported delay is a **pre-layout estimate**. The current integration does not model placement/routing parasitics, provide characterized power estimates, or summarize setup/hold violation counts. Those report fields remain `null` when unavailable. No post-layout or signoff claim is made.

Each timing scenario keeps its own report, XSTA log, timing view, and constraints while referring to the one shared mapped netlist. The consolidated JSON includes scenario results, worst reported path delay, and execution time. Power is unavailable unless a future supported analysis provides characterized data and activity inputs.

## Explainable optimization (XAI)

The `xai` package reuses Flow Manager and Corner Manager for controlled
experiments rather than invoking arbitrary tools. It parses supported JSON,
CSV, MMMC, and XSTA text reports; labels metric provenance; and generates
deterministic, allowlisted backend/library suggestions. An optional DeepSeek
client can add structured hypotheses, but those suggestions are validated and
must be tested by the same measured flows before they can influence a result.

Every baseline/candidate run is isolated under `build/xai/workspaces/` and
recorded in an append-only SQLite experiment history. The agent reports
baseline-relative area and delay changes, objective feasibility, formal
verification status, and a Pareto frontier. It can compare any configured
mapping Liberty files and the supported `xabc` and `stock-abc` backends. XABC's
default mapping worker count is four.

The built-in equivalence flow accepts only combinational designs with
available Liberty Boolean models. It rejects sequential designs because
reset/initial-state assumptions are not configured; system-level correctness
is also outside its scope. XSTA's timing remains pre-layout; unsupported
metrics such as power are explicitly unavailable. See [XAI tutorial](./XAI_TUTORIAL.md) and
[build and usage](./BUILD_AND_USAGE.md#explainable-optimization-xai).
