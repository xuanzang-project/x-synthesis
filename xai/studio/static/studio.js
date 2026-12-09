const navigation = [
  ["Dashboard", "⌂"],
  ["Projects", "▣"],
  ["PDK Manager", "◈"],
  ["Architecture Explorer", "⌘"],
  ["Constraints", "≋"],
  ["Flow Designer", "⤳"],
  ["Optimization Center", "↗"],
  ["Experiment Manager", "▤"],
  ["Timing Analysis", "◷"],
  ["Physical Design", "▱"],
  ["Verification", "✓"],
  ["Reports", "▥"],
  ["Toolchain", "⚙"],
  ["Settings", "⌁"],
];
const $ = (selector, root = document) => root.querySelector(selector);
const content = $("#page-content");
const nav = $("#navigation");
const state = { page: "Dashboard", dashboard: null, projects: [], pdks: [], jobs: [], plan: null, theme: localStorage.getItem("xai-theme") || "dark" };
document.documentElement.dataset.theme = state.theme;

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, char => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[char]);
}
function toast(message, error = false) {
  const el = document.createElement("div");
  el.className = `toast${error ? " error" : ""}`;
  el.textContent = message;
  $("#toast-region").append(el);
  setTimeout(() => el.remove(), 4800);
}
async function api(path, options = {}) {
  const response = await fetch(`/api${path}`, {
    ...options,
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
  });
  const text = await response.text();
  let data;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!response.ok) {
    const detail = data?.detail || data?.message || response.statusText;
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return data;
}
function renderNav() {
  nav.innerHTML = navigation.map(([name, icon]) =>
    `<button class="nav-item${state.page === name ? " active" : ""}" type="button" data-page="${esc(name)}"><span class="nav-icon">${icon}</span>${esc(name)}</button>`
  ).join("");
  nav.querySelectorAll("[data-page]").forEach(button => button.addEventListener("click", () => {
    state.page = button.dataset.page;
    $("#sidebar").classList.remove("open");
    renderNav();
    renderPage().catch(fail);
  }));
}
function heading(kicker, title, description, action = "") {
  return `<div class="page-heading"><div><div class="eyebrow">${esc(kicker)}</div><h1>${esc(title)}</h1><p>${esc(description)}</p></div>${action}</div>`;
}
function panel(title, subtitle, body, extra = "") {
  return `<section class="card"><div class="card-header"><div><h2>${esc(title)}</h2>${subtitle ? `<p>${esc(subtitle)}</p>` : ""}</div>${extra}</div>${body}</section>`;
}
function empty(icon, title, text, action = "") {
  return `<div class="empty-state"><div class="empty-icon">${icon}</div><strong>${esc(title)}</strong><p>${esc(text)}</p>${action}</div>`;
}
function pill(value) {
  const status = String(value || "unknown").toLowerCase();
  const kind = ["ready", "completed", "passed", "online"].includes(status) ? "good" :
    ["failed", "blocked", "cancelled", "unavailable"].includes(status) ? "bad" : "warn";
  return `<span class="pill ${kind}">${esc(status.replaceAll("_", " "))}</span>`;
}
function metric(title, value, foot, accent = false) {
  return `<section class="card metric-card"><div class="metric-title">${esc(title)}</div><div class="metric-value">${esc(value)}</div><div class="metric-foot">${esc(foot)}</div>${accent ? '<i class="metric-accent"></i>' : ""}</section>`;
}
function formatNumber(value, digits = 2) {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) return "—";
  return Number(value).toLocaleString(undefined, { maximumFractionDigits: digits });
}
function areaDelayChart(experiments) {
  const rows = [];
  for (const experiment of experiments || []) {
    const results = experiment.result?.analysis?.results || [];
    for (const result of results) {
      if (result.area != null && result.delay != null) rows.push({ area: Number(result.area), delay: Number(result.delay), name: experiment.design, backend: experiment.configuration?.backend });
    }
  }
  if (!rows.length) return `<div class="chart-empty"><span>◇</span>No measured area and timing points yet</div>`;
  const width = 620, height = 205, pad = 30;
  const maxArea = Math.max(...rows.map(p => p.area)) || 1, maxDelay = Math.max(...rows.map(p => p.delay)) || 1;
  const points = rows.map((point, index) => {
    const x = pad + (point.area / maxArea) * (width - 2 * pad);
    const y = height - pad - (point.delay / maxDelay) * (height - 2 * pad);
    return `<circle cx="${x}" cy="${y}" r="5" fill="${index % 2 ? "#72a8ff" : "#63d6a5"}"><title>${esc(point.backend || point.name)} · area ${esc(point.area)} · delay ${esc(point.delay)}</title></circle>`;
  }).join("");
  return `<div class="chart"><svg viewBox="0 0 ${width} ${height}" role="img" aria-label="Measured area versus delay chart"><path d="M${pad} ${pad}V${height-pad}H${width-pad}" fill="none" stroke="var(--line)"/><text x="${pad}" y="${height-7}" fill="var(--subtle)" font-size="9">Area (Liberty units)</text><text x="${pad}" y="14" fill="var(--subtle)" font-size="9">Delay (seconds)</text>${points}</svg></div>`;
}
function statusTable(rows, type = "project") {
  if (!rows?.length) return empty(type === "job" ? "↗" : "▣", type === "job" ? "No jobs yet" : "No records yet", type === "job" ? "Create and approve a flow plan to start an EDA job." : "Create a project or register a PDK to get started.");
  if (type === "job") return rows.map(job => `<div class="job-row"><div><div class="job-title mono">${esc(job.job_id)}</div><div class="job-meta">${esc(job.stage)} · ${new Date(job.created_at).toLocaleString()}</div></div><div class="job-actions">${pill(job.status)}${["queued", "running"].includes(job.status) ? `<button class="button danger" data-cancel="${esc(job.job_id)}">Cancel</button>` : ""}<button class="button" data-job-logs="${esc(job.job_id)}">Logs</button></div></div>`).join("");
  if (type === "pdk") return `<div class="table-wrap"><table><thead><tr><th>Name</th><th>Root</th><th>Resources</th><th>Status</th><th></th></tr></thead><tbody>${rows.map(pdk => `<tr><td><strong>${esc(pdk.name)}</strong></td><td class="mono">${esc(pdk.root)}</td><td>${esc(pdk.resource_count)}</td><td>${pill(pdk.validation_status)}</td><td><button class="button" data-pdk-detail="${esc(pdk.pdk_id)}">Inspect</button></td></tr>`).join("")}</tbody></table></div>`;
  return `<div class="table-wrap"><table><thead><tr><th>Project</th><th>Top</th><th>PDK</th><th>RTL sources</th></tr></thead><tbody>${rows.map(project => `<tr><td><strong>${esc(project.name)}</strong><div class="job-meta mono">${esc(project.project_id)}</div></td><td class="mono">${esc(project.top_module)}</td><td>${esc(project.pdk_id || "Not selected")}</td><td>${esc(project.rtl_files.length)}</td></tr>`).join("")}</tbody></table></div>`;
}
async function loadCommon() {
  const [dashboard, projects, pdks, jobs] = await Promise.all([
    api("/dashboard"), api("/projects"), api("/pdks"), api("/jobs"),
  ]);
  state.dashboard = dashboard;
  state.projects = projects;
  state.pdks = pdks;
  state.jobs = jobs;
  $("#api-dot").classList.add("online");
  $("#api-state").textContent = "Local API connected";
  $("#ai-status").innerHTML = `<i class="${dashboard.deepseek_configured ? "online" : ""}"></i> ${dashboard.deepseek_configured ? "DeepSeek configured" : "AI offline mode"}`;
}
async function renderDashboard() {
  const data = state.dashboard;
  const active = data.active_job_count;
  const tools = Object.entries(data.tools || {});
  const available = tools.filter(([, tool]) => tool.path).length;
  const runningJobs = state.jobs.filter(job => ["running", "queued"].includes(job.status));
  const recentExperiments = data.recent_experiments || [];
  const toolRows = tools.map(([name, tool]) => `<tr><td><strong>${esc(name)}</strong></td><td class="mono">${esc(tool.version || "Version unavailable")}</td><td>${tool.path ? pill("online") : pill("unavailable")}</td></tr>`).join("");
  content.innerHTML = heading("ENGINEERING OVERVIEW", "Design workspace", "Measured implementation results, project readiness, and active work.") +
    `<div class="grid metric-grid">${metric("ACTIVE PROJECTS", data.project_count, "Registered workspaces", true)}${metric("OPTIMIZATION JOBS", active, "Queued or running")}${metric("EXPERIMENT RECORDS", data.experiment_count, "Persisted XAI history")}${metric("TOOLS AVAILABLE", `${available} / ${tools.length}`, "Discovered on this host")}${metric("BEST AREA", data.best_measured_area == null ? "—" : formatNumber(data.best_measured_area), "Verified · Liberty units")}${metric("BEST DELAY", data.best_measured_delay_s == null ? "—" : `${formatNumber(data.best_measured_delay_s * 1e9, 3)} ns`, "Verified · pre-layout")}${metric("FORMAL STATUS", data.formal_status, data.latest_verified_experiment?.experiment_id || "No proven experiment")}${metric("REGISTERED PDKS", data.pdk_count, "Inventories, not compatibility signoff")}</div>` +
    `<div class="grid two-grid">${panel("Area vs. delay", "Actual measurements · area in Liberty units · XSTA pre-layout delay", areaDelayChart(recentExperiments), '<span class="pill">MEASURED DATA</span>')}${panel("System resources", "Host metrics sampled from the local operating system", `<div class="split"><span class="muted">Logical CPUs</span><strong>${esc(data.resources.cpu_logical_count ?? "—")}</strong></div><div class="resource-bar"><span style="width:${Math.min(100, data.resources.cpu_utilization_percent || 0)}%"></span></div><div class="job-meta">${data.resources.cpu_utilization_percent == null ? "CPU utilization unavailable" : `CPU ${esc(data.resources.cpu_utilization_percent)}% sampled`}</div><div class="split" style="margin-top:19px"><span class="muted">Memory available</span><strong>${data.resources.memory_available_bytes == null ? "—" : `${formatNumber(data.resources.memory_available_bytes / (1024 ** 3), 1)} GiB`}</strong></div><div class="job-meta">${data.resources.memory_total_bytes == null ? "Host memory metrics unavailable" : `of ${formatNumber(data.resources.memory_total_bytes / (1024 ** 3), 1)} GiB total`}</div><div class="notice" style="margin-top:17px"><strong>Flow boundary</strong><br>Physical design and post-route signoff are not implemented. Reported XSTA timing is pre-layout.</div>`)}</div>` +
    `<div class="grid two-grid">${panel("Current jobs", "Live status from the job manager", statusTable(runningJobs, "job"))}${panel("EDA toolchain", "Executable discovery and version checks", `<div class="table-wrap"><table><thead><tr><th>Tool</th><th>Version</th><th>Status</th></tr></thead><tbody>${toolRows}</tbody></table></div>`)}</div>` +
    `${panel("Recent experiments", "Persistent history from the existing XAI experiment database", recentExperiments.length ? `<div class="table-wrap"><table><thead><tr><th>Experiment</th><th>Design</th><th>Backend</th><th>Status</th><th>Created</th></tr></thead><tbody>${recentExperiments.slice(0, 6).map(item => `<tr><td class="mono">${esc(item.experiment_id)}</td><td><strong>${esc(item.design)}</strong></td><td>${esc(item.configuration?.backend || "—")}</td><td>${pill(item.status)}</td><td>${new Date(item.created_at).toLocaleString()}</td></tr>`).join("")}</tbody></table></div>` : empty("◷", "No experiments yet", "Start with a project and an approved optimization plan.", '<button class="button primary" data-go="Projects">Create a project</button>'))}`;
}
function renderProjects() {
  const options = [`<option value="">No PDK selected</option>`, ...state.pdks.map(pdk => `<option value="${esc(pdk.pdk_id)}">${esc(pdk.name)} · ${esc(pdk.pdk_id)}</option>`)].join("");
  content.innerHTML = heading("PROJECT SETUP", "Projects", "Register RTL workspaces without copying or modifying source files.", '<button class="button" data-refresh>↻ Refresh</button>') +
    `<div class="grid two-grid"><section class="card"><div class="card-header"><div><h2>Create a project</h2><p>RTL paths must be within the selected project directory.</p></div></div><form id="project-form"><div class="form-grid"><div class="field"><label for="project-name">Project name</label><input id="project-name" class="input" required maxlength="100" placeholder="e.g. alu8-evaluation"></div><div class="field"><label for="project-top">Top module to synthesize</label><input id="project-top" class="input" required maxlength="128" placeholder="Enter the top module name"></div><div class="field full"><label for="project-dir">Project directory</label><input id="project-dir" class="input" required placeholder="/path/to/design"></div><div class="field full"><label for="project-rtl">Verilog/SystemVerilog paths or globs · one per line</label><textarea id="project-rtl" required placeholder="/path/to/design/top.sv&#10;/path/to/design/src/*.sv&#10;rtl/*.v"></textarea><small>Use a file path for one source or a glob such as <code>src/*.sv</code> to include matching files. Relative paths are rooted at the project directory. The selected top module must be defined in the matched sources.</small></div><div class="field"><label for="project-pdk">Registered PDK</label><select id="project-pdk">${options}</select></div><div class="field"><label for="project-desc">Design description</label><input id="project-desc" class="input" placeholder="Optional notes"></div></div><details><summary class="muted" style="font-size:11px;cursor:pointer;margin:8px 0">Architecture and resource notes (optional JSON)</summary><div class="field"><label for="project-architecture">Architecture description</label><textarea id="project-architecture" placeholder='{"architecture_name":"ALU","data_width":8}'></textarea></div><div class="form-grid"><div class="field"><label for="project-objectives">Design objectives</label><textarea id="project-objectives" placeholder='{"target_frequency_mhz":100}'></textarea></div><div class="field"><label for="project-resources">Resource limits</label><textarea id="project-resources" placeholder='{"workers":4}'></textarea></div></div></details><div class="form-actions"><button class="button primary" type="submit">Create project</button></div></form></section>${panel("Registered projects", "Project inputs and selected technology", statusTable(state.projects))}</div>` +
    `<div class="notice"><strong>Safe source handling</strong><br>Project creation records paths only. RTL and registered PDK directories are never modified. Multiple Verilog/SystemVerilog files are read in the order listed.</div>`;
  $("#project-form").addEventListener("submit", createProject);
}
async function createProject(event) {
  event.preventDefault();
  const projectDirectory = $("#project-dir").value.trim();
  const rtlFiles = $("#project-rtl").value.split(/\r?\n/).map(x => x.trim()).filter(Boolean);
  try {
    const parseOptional = id => {
      const raw = $(id).value.trim();
      return raw ? JSON.parse(raw) : {};
    };
    await api("/projects", { method: "POST", body: JSON.stringify({
      name: $("#project-name").value.trim(),
      project_directory: projectDirectory,
      rtl_files: rtlFiles,
      top_module: $("#project-top").value.trim(),
      pdk_id: $("#project-pdk").value || null,
      design_description: $("#project-desc").value.trim(),
      architecture: parseOptional("#project-architecture"),
      objectives: parseOptional("#project-objectives"),
      resources: parseOptional("#project-resources"),
      constraints: {},
    }) });
    toast("Project registered");
    await loadCommon(); renderProjects();
  } catch (error) { toast(error.message, true); }
}
function renderPdk() {
  content.innerHTML = heading("TECHNOLOGY INVENTORY", "PDK Manager", "Discover technology resources read-only; compatibility remains explicit and unverified.", '<button class="button" data-refresh>↻ Refresh</button>') +
    `<div class="grid two-grid"><section class="card"><div class="card-header"><div><h2>Scan a PDK directory</h2><p>Register existing local technology files and collect provenance hashes.</p></div></div><form id="pdk-form"><div class="field"><label for="pdk-name">Display name</label><input id="pdk-name" class="input" placeholder="ihp-sg13g2" required></div><div class="field"><label for="pdk-root">PDK root directory</label><input id="pdk-root" class="input" placeholder="/path/to/pdk" required></div><div class="notice"><strong>Read-only scan</strong><br>The scanner does not write into the PDK, follows no directory symlinks, and caps resource enumeration.</div><button class="button primary" type="submit">Scan and register</button></form></section>${panel("Registered PDKs", "Discovered file inventory", statusTable(state.pdks, "pdk"))}</div><div id="pdk-detail"></div>`;
  $("#pdk-form").addEventListener("submit", async event => {
    event.preventDefault();
    try {
      const result = await api("/pdks/scan", { method: "POST", body: JSON.stringify({ name: $("#pdk-name").value.trim(), root: $("#pdk-root").value.trim() }) });
      toast(`Registered ${result.name}: ${result.resource_count} technology resources`);
      await loadCommon(); renderPdk();
    } catch (error) { toast(error.message, true); }
  });
  content.querySelectorAll("[data-pdk-detail]").forEach(button => button.addEventListener("click", async () => {
    try {
      const pdk = await api(`/pdks/${encodeURIComponent(button.dataset.pdkDetail)}`);
      $("#pdk-detail").innerHTML = panel(
        `${pdk.name} resources`,
        `${pdk.resource_count} discovered files · compatibility unverified`,
        pdk.resources.length
          ? `<div class="table-wrap"><table><thead><tr><th>Path</th><th>Type</th><th>SHA-256</th><th>Liberty parse</th></tr></thead><tbody>${pdk.resources.map(resource => `<tr><td class="mono">${esc(resource.relative_path)}</td><td>${esc(resource.resource_type)}</td><td class="mono">${esc(resource.sha256 || resource.hash_status)}</td><td>${esc(resource.parse_status || "—")}</td></tr>`).join("")}</tbody></table></div>`
          : empty("◈", "No technology resources found", "Check the selected root and supported file extensions.")
      );
    } catch (error) { toast(error.message, true); }
  }));
}
function projectSelect(id = "project-select") {
  return `<select class="input" id="${id}" required><option value="">Select a project</option>${state.projects.map(project => `<option value="${esc(project.project_id)}">${esc(project.name)} · ${esc(project.top_module)}</option>`).join("")}</select>`;
}
function renderArchitecture() {
  content.innerHTML = heading("RTL STRUCTURE", "Architecture Explorer", "Inspect Yosys-elaborated hierarchy and structural cell counts; naming hints are not architectural proof.") +
    `<div class="grid two-grid"><section class="card"><div class="field"><label for="architecture-project">Project</label>${projectSelect("architecture-project")}</div><div class="field"><label for="architecture-frontend">RTL frontend</label><select id="architecture-frontend"><option value="slang">Yosys-Slang</option><option value="verilog">Verilog/SystemVerilog</option></select></div><button class="button primary" id="analyze-rtl">Analyze RTL</button></section><section class="card"><div class="card-header"><div><h2>Analysis result</h2><p>Produced by the actual Yosys executable</p></div></div><pre class="log-window" id="architecture-result">No analysis has been run.</pre></section></div>`;
  $("#analyze-rtl").addEventListener("click", async () => {
    try {
      const result = await api("/architecture/analyze", { method: "POST", body: JSON.stringify({ project_id: $("#architecture-project").value, frontend: $("#architecture-frontend").value }) });
      $("#architecture-result").textContent = JSON.stringify(result, null, 2);
    } catch (error) { toast(error.message, true); }
  });
}
function renderConstraints() {
  const options = [`<option value="">Select a project to edit</option>`, ...state.projects.map(project => `<option value="${esc(project.project_id)}">${esc(project.name)}</option>`)].join("");
  content.innerHTML = heading("TIMING REQUIREMENTS", "Constraints", "Validate what the current XSTA adapter supports and surface unsupported assumptions.") +
    `<div class="grid two-grid"><section class="card"><div class="field"><label for="constraint-project">Project</label><select class="input" id="constraint-project">${options}</select></div><div class="field"><label for="constraint-json">Constraint object (JSON)</label><textarea id="constraint-json" style="min-height:320px">${esc(JSON.stringify({ clock_port: null, clock_period_ns: null, clock_uncertainty_ns: null, clock_latency_ns: null, input_delay_ns: null, output_delay_ns: null, input_transition_ps: 50, output_load_ff: 2, false_paths: [], multicycle_paths: [], clock_groups: [], generated_clocks: [] }, null, 2))}</textarea><small>Supported in this integration: clock port/period, global input transition, and global output load. Other SDC constraints are reported unsupported.</small></div><div class="form-actions"><button class="button" id="validate-constraints">Validate</button><button class="button primary" id="save-constraints">Save to project</button></div></section><section class="card"><div class="card-header"><div><h2>Validation</h2><p>Only supported constraints are emitted</p></div></div><pre class="log-window" id="constraint-result">Select a project, edit its constraints, then validate and save.</pre></section></div>`;
  $("#constraint-project").addEventListener("change", () => {
    const project = state.projects.find(item => item.project_id === $("#constraint-project").value);
    if (project) $("#constraint-json").value = JSON.stringify(project.constraints || {}, null, 2);
  });
  $("#validate-constraints").addEventListener("click", async () => {
    try {
      const payload = JSON.parse($("#constraint-json").value);
      const result = await api("/constraints/validate", { method: "POST", body: JSON.stringify(payload) });
      $("#constraint-result").textContent = JSON.stringify(result, null, 2);
    } catch (error) { toast(error.message, true); }
  });
  $("#save-constraints").addEventListener("click", async () => {
    try {
      const projectId = $("#constraint-project").value;
      if (!projectId) throw new Error("Select a project before saving constraints");
      const constraints = JSON.parse($("#constraint-json").value);
      const validation = await api("/constraints/validate", { method: "POST", body: JSON.stringify(constraints) });
      if (!validation.valid) throw new Error("Constraints contain unsupported XSTA commands; see validation details");
      await api(`/projects/${encodeURIComponent(projectId)}/constraints`, {
        method: "PUT",
        body: JSON.stringify({ constraints }),
      });
      await loadCommon();
      $("#constraint-result").textContent = JSON.stringify(validation, null, 2);
      toast("Constraints saved to project");
    } catch (error) { toast(error.message, true); }
  });
}
function renderFlowDesigner() {
  content.innerHTML = heading("APPROVAL GATE", "Flow Designer", "Build an explainable plan from registered project inputs. Execution requires explicit approval.") +
    `<div class="grid two-grid"><section class="card"><div class="field"><label for="flow-project">Project</label>${projectSelect("flow-project")}</div><div class="field"><label for="flow-mapping">Mapping Liberty paths or globs · one per line</label><textarea id="flow-mapping" placeholder="/path/to/lib/*tt*.lib"></textarea><small>Each line may be a .lib/.liberty file or a glob. Matching files become independent mapping candidates.</small></div><div class="field"><label for="flow-timing">Timing Liberty path or glob</label><input class="input" id="flow-timing" placeholder="/path/to/timing.lib"><small>Must resolve to one file. If a glob matches multiple files, it must include exactly one selected mapping Liberty; otherwise choose a specific timing file.</small></div><div class="form-grid"><div class="field"><label for="flow-backend">Mapping backend(s)</label><select id="flow-backend"><option value="xabc">XABC</option><option value="stock-abc">Stock ABC</option><option value="both">Compare independently</option></select></div><div class="field"><label for="flow-objective">Objective</label><select id="flow-objective"><option value="balanced">Balanced PPA</option><option value="timing">Timing</option><option value="area">Area</option><option value="mcmm">MCMM</option></select></div><div class="field"><label for="flow-workers">XABC workers</label><input class="input" id="flow-workers" type="number" min="1" value="4"></div><div class="field"><label for="flow-budget">Experiment budget</label><input class="input" id="flow-budget" type="number" min="1" max="100" value="4"></div></div><label class="inline-list muted" style="font-size:11px"><input id="flow-ai" type="checkbox"> Enable optional DeepSeek recommendations</label><div class="notice">Set a clock and constraints in the <strong>Constraints</strong> view before planning timing-driven objectives.</div><div class="form-actions"><button class="button primary" id="create-plan">Generate execution plan</button></div></section><section class="card"><div class="card-header"><div><h2>Proposed execution plan</h2><p id="plan-subtitle">No plan yet</p></div></div><div id="plan-stages">${empty("⤳", "Plan before execution", "A plan reports missing tools, PDKs, libraries, and timing inputs.")}</div><div class="form-actions" id="plan-actions"></div></section></div>`;
  $("#create-plan").addEventListener("click", createPlan);
}
async function createPlan() {
  const project = state.projects.find(item => item.project_id === $("#flow-project").value);
  if (!project) return toast("Select a project first", true);
  try {
    const updatedProject = await api(`/projects/${encodeURIComponent(project.project_id)}`);
    const backends = $("#flow-backend").value === "both" ? ["xabc", "stock-abc"] : [$("#flow-backend").value];
    const mapping = $("#flow-mapping").value.split(/\r?\n/).map(value => value.trim()).filter(Boolean);
    state.plan = await api("/flows/plan", { method: "POST", body: JSON.stringify({
      project_id: updatedProject.project_id,
      mapping_liberties: mapping,
      timing_liberty: $("#flow-timing").value.trim(),
      backends,
      objective: $("#flow-objective").value,
      workers: Number($("#flow-workers").value),
      max_experiments: Number($("#flow-budget").value),
      enable_deepseek: $("#flow-ai").checked,
    }) });
    renderPlan();
  } catch (error) { toast(error.message, true); }
}
function renderPlan() {
  const plan = state.plan;
  $("#plan-subtitle").textContent = `${plan.plan_id} · ${plan.plan.objective}`;
  $("#plan-stages").innerHTML = `<div class="plan-flow">${plan.plan.stages.map((stage, index) => `<div class="plan-stage"><span class="stage-num">${String(index + 1).padStart(2, "0")}</span><div><strong>${esc(stage.name)}</strong><small>${esc(stage.explanation)}</small></div>${pill(stage.status)}</div>`).join("")}</div>`;
  $("#plan-actions").innerHTML = `<span>${pill(plan.plan.status)}</span>${plan.plan.status === "ready" && !plan.approved ? `<button class="button primary" id="approve-plan">Approve plan</button>` : ""}${plan.approved ? `<button class="button primary" id="execute-plan">Execute approved plan</button>` : ""}`;
  $("#approve-plan")?.addEventListener("click", approvePlan);
  $("#execute-plan")?.addEventListener("click", executePlan);
}
async function approvePlan() {
  try {
    state.plan = await api(`/flows/${encodeURIComponent(state.plan.plan_id)}/approve`, { method: "POST" });
    renderPlan(); toast("Plan approved");
  } catch (error) { toast(error.message, true); }
}
async function executePlan() {
  try {
    await api(`/flows/${encodeURIComponent(state.plan.plan_id)}/execute`, { method: "POST" });
    toast("EDA job queued");
    state.page = "Optimization Center"; renderNav(); await loadCommon(); renderJobs();
  } catch (error) { toast(error.message, true); }
}
function renderJobs() {
  const rows = state.jobs;
  content.innerHTML = heading("LIVE EXECUTION", "Optimization Center", "Monitor approved XAI optimization jobs and inspect managed logs.", '<button class="button" data-refresh>↻ Refresh</button>') +
    `<div class="grid two-grid"><section class="card"><div class="card-header"><div><h2>Jobs</h2><p>Status is persisted by the local job manager</p></div>${pill(`${rows.filter(row => ["running", "queued"].includes(row.status)).length} active`)}</div>${statusTable(rows, "job")}</section><section class="card"><div class="card-header"><div><h2>Current report</h2><p>Selected job's output and diagnostics</p></div></div><pre class="log-window" id="job-detail">Select “Logs” to inspect a job's output.</pre></section></div>`;
  content.querySelectorAll("[data-cancel]").forEach(button => button.addEventListener("click", async () => {
    try { await api(`/jobs/${encodeURIComponent(button.dataset.cancel)}/cancel`, { method: "POST" }); toast("Cancellation requested"); await loadCommon(); renderJobs(); }
    catch (error) { toast(error.message, true); }
  }));
  content.querySelectorAll("[data-job-logs]").forEach(button => button.addEventListener("click", async () => {
    try {
      const [logs, job] = await Promise.all([api(`/jobs/${encodeURIComponent(button.dataset.jobLogs)}/logs`), api(`/jobs/${encodeURIComponent(button.dataset.jobLogs)}`)]);
      $("#job-detail").textContent = `${logs.lines.join("\n")}\n\n--- report ---\n${JSON.stringify(job.report, null, 2)}`;
    } catch (error) { toast(error.message, true); }
  }));
}
async function renderExperiments() {
  const experiments = await api("/experiments?limit=250");
  content.innerHTML = heading("PERSISTENT HISTORY", "Experiment Manager", "Compare measurements and proof results from the existing XAI database.") +
    panel("Experiments", "All entries are linked to recorded configurations and reports", experiments.length ? `<div class="table-wrap"><table><thead><tr><th>Experiment</th><th>Design</th><th>Mapper</th><th>Library</th><th>Status</th><th>Result</th></tr></thead><tbody>${experiments.map(item => {
      const result = item.result?.analysis?.results?.[0] || {};
      return `<tr><td class="mono">${esc(item.experiment_id)}</td><td><strong>${esc(item.design)}</strong></td><td>${esc(item.configuration?.backend || "—")}</td><td class="mono">${esc(item.configuration?.mapping_library || "—")}</td><td>${pill(item.status)}</td><td>${result.area == null ? "—" : `${formatNumber(result.area)} area · ${formatNumber(result.delay * 1e9, 3)} ns`}</td></tr>`;
    }).join("")}</tbody></table></div>` : empty("◷", "No experiments yet", "Run an approved optimization flow to populate measured history."));
}
async function renderReports() {
  const experiments = await api("/experiments?limit=1000");
  const records = experiments.flatMap(experiment => (experiment.result?.analysis?.results || []).map(result => ({ experiment, result })));
  content.innerHTML = heading("ENGINEERING REPORTS", "Reports", "PPA comparisons are measured; timing is pre-layout and area uses Liberty units.", '<a class="button" href="/api/experiments">Export JSON</a><a class="button primary" href="/api/reports/experiments.csv">Export CSV</a>') +
    `<div class="grid two-grid">${panel("Measured area vs. delay", "One point per report result", areaDelayChart(experiments))}${panel("Report scope", "Evidence and known boundaries", `<div class="notice success"><strong>Traceability</strong><br>Metrics originate from the persisted XAI experiment analysis.</div><div class="split"><span class="muted">Measured result rows</span><strong>${records.length}</strong></div><div class="split" style="margin-top:13px"><span class="muted">Formal passes</span><strong>${experiments.filter(item => item.result?.formal?.status === "passed").length}</strong></div><div class="notice"><strong>Not signoff</strong><br>Physical area, power, post-route timing, DRC, and LVS are not available in this release.</div>`)}</div>` +
    panel("PPA details", "Per-experiment measured values", records.length ? `<div class="table-wrap"><table><thead><tr><th>Design / mapper</th><th>Area (Liberty)</th><th>Delay (ns)</th><th>Area quality</th><th>Timing quality</th><th>Formal</th></tr></thead><tbody>${records.map(({ experiment, result }) => `<tr><td><strong>${esc(experiment.design)}</strong><div class="job-meta">${esc(experiment.configuration?.backend || "—")}</div></td><td>${formatNumber(result.area)}</td><td>${formatNumber(result.delay * 1e9, 3)}</td><td>${esc(result.metrics?.area?.quality || "unavailable")}</td><td>${esc(result.metrics?.timing?.quality || "unavailable")}</td><td>${pill(experiment.result?.formal?.status || "unknown")}</td></tr>`).join("")}</tbody></table></div>` : empty("▥", "No report data", "Measured reports appear here after an optimization run."));
}
function renderTiming() {
  content.innerHTML = heading("STATIC TIMING", "Timing Analysis", "Inspect timing metrics from XAI reports; current XSTA integration is pre-layout only.") +
    `<div class="grid two-grid"><section class="card"><div class="field"><label for="timing-report">Report file path · JSON, CSV, or supported XSTA text</label><input id="timing-report" class="input" placeholder="/path/to/report.json"></div><button class="button primary" id="analyze-report">Analyze report</button></section><section class="card"><div class="card-header"><div><h2>Analysis</h2><p>Unavailable metrics remain unpopulated</p></div></div><pre class="log-window" id="timing-result">No report has been analyzed.</pre></section></div><div class="notice"><strong>Scope</strong><br>Do not interpret these values as post-route or signoff timing. Full SDC semantics are not supported.</div>`;
  $("#analyze-report").addEventListener("click", async () => {
    try {
      const result = await api("/reports/analyze", { method: "POST", body: JSON.stringify({ report: $("#timing-report").value.trim() }) });
      $("#timing-result").textContent = JSON.stringify(result, null, 2);
    } catch (error) { toast(error.message, true); }
  });
}
function renderToolchain() {
  const tools = Object.entries(state.dashboard.tools || {});
  content.innerHTML = heading("LOCAL EXECUTION", "Toolchain", "Executable discovery from the existing Flow Manager; versions are probed from this host.") +
    `<div class="grid metric-grid">${metric("TOOLS DISCOVERED", tools.filter(([,tool]) => tool.path).length, "Available executable paths", true)}${metric("LOGICAL CORES", state.dashboard.resources.cpu_logical_count ?? "—", "Host-reported CPU count")}${metric("CPU SAMPLE", state.dashboard.resources.cpu_utilization_percent == null ? "—" : `${state.dashboard.resources.cpu_utilization_percent}%`, "Measured from /proc/stat")}${metric("MEMORY AVAILABLE", state.dashboard.resources.memory_available_bytes == null ? "—" : `${formatNumber(state.dashboard.resources.memory_available_bytes / (1024 ** 3), 1)} GiB`, "Host-reported available RAM")}</div>` +
    panel("Tool inventory", "Configured override, install path, and discovered binary versions", `<div class="table-wrap"><table><thead><tr><th>Component</th><th>Executable</th><th>Version</th><th>SHA-256</th><th>Status</th></tr></thead><tbody>${tools.map(([name, tool]) => `<tr><td><strong>${esc(name)}</strong></td><td class="mono">${esc(tool.path || "Not found")}</td><td>${esc(tool.version || "Not detected")}</td><td class="mono">${esc(tool.binary_sha256 || "—")}</td><td>${tool.path ? pill("online") : pill("unavailable")}</td></tr>`).join("")}</tbody></table></div>`);
}
function renderPhysical() {
  content.innerHTML = heading("PHYSICAL IMPLEMENTATION", "Physical Design", "OpenROAD integration is planned; no physical implementation stages are enabled yet.") +
    `<div class="grid three-grid">${["Floorplanning", "Placement and clock tree", "Routing and extraction", "Post-route STA", "DRC / LVS", "RTL-to-GDSII"].map(name => `<section class="card"><div class="card-header"><h2>${esc(name)}</h2>${pill("unavailable")}</div><p class="muted" style="font-size:11px;line-height:1.6">No supported, validated physical-design adapter is configured. This stage is never marked complete.</p></section>`).join("")}</div>`;
}
function renderPlaceholder(name) {
  const descriptions = {
    Verification: "Available combinational equivalence evidence is shown with each optimization experiment. Sequential proofs are not currently supported by the XAI equivalence gate.",
    Settings: "This local-only first increment reads DeepSeek configuration from environment variables. API keys are never displayed or persisted.",
  };
  content.innerHTML = heading("STUDIO MODULE", name, descriptions[name] || `${name} capabilities are being integrated incrementally.`) +
    `<section class="card">${empty("◇", "No standalone module configured", descriptions[name] || "Use the Flow Designer and reports for currently supported workflows.")}</section>`;
}
async function renderPage() {
  $("#page-title").textContent = state.page;
  if (state.page === "Dashboard") return renderDashboard();
  if (state.page === "Projects") return renderProjects();
  if (state.page === "PDK Manager") return renderPdk();
  if (state.page === "Architecture Explorer") return renderArchitecture();
  if (state.page === "Constraints") return renderConstraints();
  if (state.page === "Flow Designer") return renderFlowDesigner();
  if (state.page === "Optimization Center") return renderJobs();
  if (state.page === "Experiment Manager") return renderExperiments();
  if (state.page === "Reports") return renderReports();
  if (state.page === "Timing Analysis") return renderTiming();
  if (state.page === "Physical Design") return renderPhysical();
  if (state.page === "Toolchain") return renderToolchain();
  return renderPlaceholder(state.page);
}
function fail(error) {
  $("#api-dot").classList.remove("online");
  $("#api-state").textContent = "Local API unavailable";
  content.innerHTML = heading("CONNECTION ERROR", "Studio API unavailable", "Start the local XAI Studio server and refresh the page.") +
    `<div class="notice error"><strong>Could not load studio data</strong><br>${esc(error.message || error)}</div><a href="/docs" class="button">Open API documentation</a>`;
}
document.addEventListener("click", event => {
  if (event.target.closest("[data-refresh]")) {
    loadCommon().then(renderPage).catch(fail);
  }
  const go = event.target.closest("[data-go]");
  if (go) {
    state.page = go.dataset.go; renderNav(); renderPage().catch(fail);
  }
});
$("#theme-toggle").addEventListener("click", () => {
  state.theme = state.theme === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = state.theme;
  localStorage.setItem("xai-theme", state.theme);
});
$("#mobile-menu").addEventListener("click", () => $("#sidebar").classList.toggle("open"));
renderNav();
loadCommon().then(renderPage).catch(fail);
setInterval(async () => {
  try {
    if (!document.hidden) {
      await loadCommon();
      if (["Dashboard", "Optimization Center"].includes(state.page)) await renderPage();
    }
  } catch { /* The next visible poll will retry the local API. */ }
}, 5000);
