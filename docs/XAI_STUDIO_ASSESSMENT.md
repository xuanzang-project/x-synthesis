# XAI Studio architecture assessment

## Repository baseline

- The repository is a Python/Make-based synthesis suite with no existing web
  application or frontend package manager configuration.
- `xai/agent`, `report_analyzer`, `optimization_advisor`, and
  `experiment_manager` already provide bounded optimization, immutable
  experiment results, SQLite history, report analysis, and deterministic
  recommendations. `xai/cli.py` exposes these capabilities.
- `orchestration/flow_manager` owns RTL synthesis, XABC/stock-ABC mapping,
  XSTA analysis, tool discovery, and subprocess timeouts.
- `orchestration/corner_manager` owns common-mapped-netlist multi-corner
  analysis. XSTA accepts only the documented constraint subset and reports
  pre-layout estimates.
- The project targets Python 3.9+ and currently has no FastAPI, Pydantic,
  Uvicorn, or frontend dependencies in its runtime manifest.
- Existing smoke designs and generated Liberty files support repeatable local
  ALU testing. They are not characterized PDK views.

## Integration approach

1. Keep the existing CLI and synthesis flows as the source of truth; expose
   them through a local application API rather than duplicating mapping or
   timing logic.
2. Keep project, PDK, flow-plan, job, and audit records in a separate SQLite
   database so existing experiment-history tables and immutability remain
   unchanged.
3. Treat PDK discovery as read-only inventory. Hash discovered resources,
   report Liberty parse/cell metadata, and do not infer compatibility from
   filenames.
4. Build flow plans from discovered inputs and tool availability. Distinguish
   executable, blocked, and not-implemented stages; require explicit approval
   before launching EDA jobs.
5. Restrict launched jobs to structured XAI optimization arguments and
   existing supported backends. Do not accept shell commands or LLM-generated
   execution input.
6. Support projects with multiple Verilog/SystemVerilog sources and an
   explicitly selected top module throughout synthesis and formal checks.
7. Bind the local service to loopback by default. Add a lightweight local web
   interface without introducing a second framework/build tool where the
   repository has no frontend stack.

## Risks and boundaries

- PDK layouts vary; discovery must be bounded and conservative, and
  compatibility must remain unverified until cells, functions, and timing
  views are checked by the existing flow.
- RTL structure should be reported from Yosys elaboration where available.
  Lexical signal-name heuristics are hints only and cannot establish
  architecture, clock-domain safety, or behavior.
- XSTA does not support full SDC, power characterization, placement, routing,
  or signoff. Physical-design stages must remain explicitly unavailable until
  a separately validated backend exists.
- Jobs are long-running external processes. Their arguments, workspaces,
  timeouts, logs, state transitions, and cancellation behavior need explicit
  control and persistent records.
- DeepSeek remains optional and may only return validated recommendations;
  measured tool outputs and real proof results remain authoritative.

## Incremental delivery boundary

The first Studio increment should establish the architecture assessment,
local API/web shell, project/PDK inventory, multi-file RTL and constraint
inspection, explainable flow plans, approved asynchronous optimization jobs,
toolchain/resource status, and focused tests. Physical design, advanced
architecture inference, complete SDC semantics, multi-user authentication,
and RTL-to-GDSII remain future phases rather than implied capabilities.
