# Liberty sweep tutorial

For iterative, equivalence-gated optimization with stored experiment history,
see the [XAI tutorial](./XAI_TUTORIAL.md). This tutorial focuses on producing
a final CSV comparison across any number of mapping Liberty files.

This tutorial compares several standard-cell mapping Liberty files with one
RTL design and produces a CSV summary. Each candidate library is an
independent mapping run; all runs use the same timing Liberty and timing
options.

## 1. Prepare the inputs

Build or install the runtime tools and choose:

- The RTL source and top module.
- One or more characterized mapping Liberty files (`.lib`).
- A timing Liberty containing the mapped cell definitions needed for timing
  analysis. This is passed once and is not part of the candidate list.

The repository's generated smoke-test Liberty files are only for checking
tool integration, not for PDK or signoff results.

## 2. Run a sweep with Make

Pass the candidate mapping libraries as a space-separated list:

```sh
make synthesis-sweep \
  RTL=path/to/design.sv TOP=design \
  MAP_LIBERTIES="pdk/fast.lib pdk/low_area.lib pdk/low_power.lib" \
  LIBERTY=pdk/timing.lib BACKEND=xabc WORKERS=4
```

`WORKERS` is configurable; four XABC workers is the default. Use another
positive integer to change it. Select `BACKEND=stock-abc` or
`BACKEND=compare` if you want the Yosys baseline or both independent mappers.

The default output is:

```text
build/results/design-sweep/
  liberty_sweep.csv
  runs/
    001-fast/
      report.json
      ...
    002-low_area/
      report.json
      ...
```

Set `SWEEP_OUT=...` and `SWEEP_CSV=...` to customize the output directory and
CSV path. Use the same `TOP` and input paths on future runs if you want to
compare reports consistently.

## 3. Or run the Python command directly

Repeat `--map-liberty` once for every candidate:

```sh
python3 orchestration/flow_manager/flow.py sweep \
  --rtl path/to/design.sv --top design \
  --map-liberty pdk/fast.lib \
  --map-liberty pdk/low_area.lib \
  --map-liberty pdk/low_power.lib \
  --liberty pdk/timing.lib --backend xabc --workers 4 \
  --out build/results/design-sweep
```

The CSV is written to `--out/liberty_sweep.csv` unless `--csv-output` names a
different path.

## 4. Read the CSV

There is a result row for each library and selected mapper. Important fields
include:

- `mapping_library_name`, `mapping_liberty`, and `mapping_liberty_sha256`:
  identify the exact mapping input.
- `status` and `error`: show whether mapping and analysis succeeded.
- `mapped_cell_count`, `cell_count_by_type`, and `cell_area`: summarize the
  mapped implementation. Area is in Liberty units, not physical area.
- `critical_path_delay_s` and `worst_setup_slack_s`: timing values from XSTA.
  These are pre-layout estimates.
- `xabc_workers` and the runtime columns: record the worker setting and
  execution time.
- `report_json`: links to the detailed report and artifacts for that run.

Metrics unsupported by the current flow, including summarized violation
counts and power, are blank. If one candidate fails, its failure is included
in the CSV, the remaining candidates still run, and the overall command exits
with a nonzero status.
