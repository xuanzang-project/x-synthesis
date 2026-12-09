# Explainable optimization tutorial

XAI compares measured synthesis and timing outcomes, explains the selected
candidate relative to a baseline, and stores the experiment history. It
reuses the existing Flow Manager and Corner Manager. It does not translate
natural-language recommendations into shell commands.

## 1. Prepare design and library inputs

For production runs, supply RTL, a characterized mapping Liberty, and a
functionally compatible timing Liberty. The generated `minimal_timing.lib`
and the checked-in MMMC scenarios are synthetic smoke-test fixtures only.

XABC is Xuanzang's patched ABC mapper with multi-CPU mapping support. The
default is four workers; pass `--workers N` to set another positive count.
The separately selectable `stock-abc` is the Yosys-provided baseline mapper.

## 2. Run an optimization

The Make target runs the ALU8 smoke design using the default fixture inputs:

```sh
make xai-optimize
```

For a real design, select as many mapping libraries as needed and specify
backend(s), objective, constraints, and output locations:

```sh
python3 -m xai optimize \
  --rtl path/to/design.sv --top design \
  --map-liberty pdk/fast.lib \
  --map-liberty pdk/low_area.lib \
  --liberty pdk/timing.lib \
  --backend xabc --backend stock-abc \
  --objective balanced \
  --max-area 1200 --max-delay 2e-9 \
  --max-experiments 4 --max-parallel-jobs 1 --workers 4 \
  --database build/xai/experiments.sqlite \
  --workspace build/xai/workspaces \
  --output build/xai/design-optimization.json
```

In Studio's **Flow Designer**, mapping-library entries can also be globs such
as `/path/to/lib/*tt*.lib`; each matching file becomes an independent mapping
candidate. The timing Liberty must resolve to one file. If its glob matches
multiple files, Studio uses the sole selected mapping Liberty that also matches
that glob; otherwise provide a specific timing Liberty path. For multi-corner
timing analysis, use the `mcmm` objective and a scenario configuration instead
of relying on an ambiguous timing-library glob.

For RTL split across multiple files, repeat `--rtl` for every source; the
selected `--top` module must be defined in those files:

```sh
python3 -m xai optimize \
  --rtl path/to/design/top.sv --rtl path/to/design/alu.v \
  --top top --map-liberty pdk/typical.lib --liberty pdk/typical.lib \
  --backend xabc --workers 4
```

Each evaluated backend/library combination is independently mapped from the same
unmapped design. `--max-experiments` is a hard limit on the evaluated
baseline/candidate runs; `--max-parallel-jobs` bounds simultaneous
experiments. An experiment that exceeds an objective limit is recorded but
not selected as feasible. Supported objectives:

- `timing`: rank by measured/pre-layout delay.
- `area`: rank by Liberty cell-area sum.
- `balanced`: compare area and delay together.
- `mcmm`: rank using the worst reported scenario delay for the common mapped
  implementation.

## 3. Run common-implementation MMMC

Set a scenario file for MMMC analysis:

```sh
python3 -m xai optimize \
  --rtl examples/alu8.v --top alu8 \
  --objective mcmm \
  --scenario-config orchestration/corner_manager/scenarios.json \
  --max-experiments 2 --workers 4 --timing-workers 2 \
  --database build/xai/mcmm.sqlite \
  --workspace build/xai/mcmm-workspaces \
  --output build/xai/mcmm-optimization.json
```

Each experiment maps once, then evaluates that mapped netlist across all
configured timing scenarios. It does not perform separate per-corner mapping.
Use characterized, compatible Liberty views and constraints for production
designs; the checked-in scenario file is only for smoke testing.

## 4. Read the report and history

The JSON report includes experiment IDs, configuration and rationale,
per-run report/analysis, measured-versus-unavailable metric labels, formal
status, objective feasibility, baseline-relative area/delay deltas, the
selected experiment ID, and the Pareto frontier. A candidate can improve one
metric and regress another; both deltas are reported rather than hiding the
trade-off. The JSON report and SQLite history are separate outputs.

Inspect experiment history or analyze an existing report:

```sh
python3 -m xai experiments list --database build/xai/experiments.sqlite
python3 -m xai report --design design \
  --database build/xai/experiments.sqlite \
  --output build/xai/history-summary.json
python3 -m xai analyze --report build/results/design-sweep/liberty_sweep.csv
```

For a CSV comparison specifically across multiple mapping libraries, use
`make synthesis-sweep` or the flow manager's `sweep` command described in the
[Liberty sweep tutorial](./TUTORIAL.md).

## 5. Optional DeepSeek recommendations

Without credentials, XAI uses deterministic offline suggestions. To enable
the optional API client, set the API key in the environment without placing
it in source control:

```sh
export DEEPSEEK_API_KEY='...'
export DEEPSEEK_MODEL='deepseek-chat'
python3 -m xai optimize --rtl path/to/design.sv --top design \
  --map-liberty pdk/fast.lib --liberty pdk/timing.lib
```

The client also accepts `DEEPSEEK_BASE_URL` and `DEEPSEEK_TIMEOUT`. It retries
transient failures, validates response structure, and accepts only
allowlisted strategies. LLM suggestions remain hypotheses; measured results
and formal checks determine acceptance. The API key is read from the
environment and is not written to experiment records.

## 6. Use XAI Studio locally

Install the optional web dependencies and start the loopback-only browser UI:

```sh
python3 -m pip install -r requirements-xai-studio.txt
make xai-studio
```

Open `http://127.0.0.1:8765`. In **Projects**, register a project directory,
the top module to synthesize, and every required Verilog/SystemVerilog source
path or glob (one per line, for example `/home/user/design/src/*.sv` or
`rtl/*.v`; relative paths are rooted at the project directory). The selected
top module must be defined across the matched sources. In **PDK Manager**, scan a technology root
to inventory its Liberty files; discovery does not certify PDK compatibility.
In **Constraints**, enter the clock period and supported global I/O constraints
when timing-driven analysis is needed.

In **Flow Designer**, select the project, enter one or more mapping Liberty
paths (one per line), choose a compatible timing Liberty and mapping backend,
and set the objective and experiment budget. XABC defaults to four workers.
Generate the plan, review its readiness and limitations, then explicitly
approve it before starting the job. **Optimization Center** shows status and
logs and allows active jobs to be cancelled. **Experiment Manager** displays
recorded runs; **Reports** provides measured PPA comparisons and an **Export
CSV** download for experiment history.

Studio binds only to loopback and has no authentication; do not expose it to
an untrusted network. Projects can include multiple `.v` and `.sv` source files
and specify the top module explicitly. The existing XSTA constraint subset is
supported. Timing results are pre-layout, and physical design, routing,
DRC/LVS, and signoff are not implemented. See the
[Studio architecture assessment](./XAI_STUDIO_ASSESSMENT.md) and
[build and usage guide](./BUILD_AND_USAGE.md) for details.

## Scope and limitations

The built-in formal gate handles combinational RTL-to-mapped-netlist
equivalence using Yosys equivalence commands and Liberty Boolean models.
Sequential designs are rejected because reset/initial-state assumptions are
not configured; supporting them requires a separate proof setup. Area is in
Liberty units, and XSTA timing is pre-layout; neither should be described as
physical area or signoff timing. Power is unavailable unless an input report
supplies a supported value.
