/**
 * Dashboard app logic (vanilla JS, no build step).
 * Talks to the REST API via api.js and to the WebSocket live-update feed
 * for the Overview tab; other tabs poll every few seconds since they show
 * tabular detail the snapshot event doesn't carry.
 */
let currentUser = null;
let allQueues = [];
let allProjects = [];
let allOrgs = [];
let jobsPage = 1;
let ws = null;
let throughputChart = null;
let selectedJobId = null;

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

function showScreen(id) {
  $$(".screen").forEach((s) => s.classList.add("hidden"));
  $(`#${id}`).classList.remove("hidden");
}

function fmtDate(iso) {
  if (!iso) return "—";
  return new Date(iso + (iso.endsWith("Z") ? "" : "Z")).toLocaleString();
}

function statusPill(status) {
  return `<span class="status-pill status-${status}">${status}</span>`;
}

// ---------------- boot ----------------
window.addEventListener("DOMContentLoaded", () => {
  $("#api-base").value = Api.base();
  $("#api-base").addEventListener("change", (e) => Api.setBase(e.target.value.trim()));

  $("#login-form").addEventListener("submit", onLogin);
  $("#register-form").addEventListener("submit", onRegister);
  $("#logout-btn").addEventListener("click", onLogout);

  $$("#tabs button").forEach((btn) => btn.addEventListener("click", () => switchTab(btn.dataset.tab)));

  $("#org-form").addEventListener("submit", onCreateOrg);
  $("#project-form").addEventListener("submit", onCreateProject);
  $("#queue-form").addEventListener("submit", onCreateQueue);
  $("#job-form").addEventListener("submit", onCreateJob);
  $("#job-type").addEventListener("change", onJobTypeChange);
  $("#jobs-filter-queue").addEventListener("change", () => { jobsPage = 1; loadJobs(); });
  $("#jobs-filter-status").addEventListener("change", () => { jobsPage = 1; loadJobs(); });
  $("#jobs-refresh").addEventListener("click", loadJobs);
  $("#close-detail").addEventListener("click", () => $("#job-detail-panel").style.display = "none");

  tryAutoLogin();
});

async function tryAutoLogin() {
  if (!Api.token()) return showScreen("login-screen");
  try {
    currentUser = await Api.me();
    enterApp();
  } catch (e) {
    Api.clearToken();
    showScreen("login-screen");
  }
}

async function onLogin(e) {
  e.preventDefault();
  $("#login-error").classList.add("hidden");
  try {
    await Api.login($("#login-email").value.trim(), $("#login-password").value);
    currentUser = await Api.me();
    enterApp();
  } catch (err) {
    $("#login-error").textContent = err.message;
    $("#login-error").classList.remove("hidden");
  }
}

async function onRegister(e) {
  e.preventDefault();
  $("#login-error").classList.add("hidden");
  try {
    await Api.register($("#reg-name").value.trim(), $("#reg-email").value.trim(), $("#reg-password").value);
    await Api.login($("#reg-email").value.trim(), $("#reg-password").value);
    currentUser = await Api.me();
    enterApp();
  } catch (err) {
    $("#login-error").textContent = err.message;
    $("#login-error").classList.remove("hidden");
  }
}

function onLogout() {
  Api.clearToken();
  if (ws) ws.close();
  showScreen("login-screen");
}

async function enterApp() {
  $("#whoami").textContent = `${currentUser.full_name} (${currentUser.email})`;
  showScreen("app-screen");
  await refreshOrgProjectQueueDropdowns();
  await refreshOverview();
  await loadQueues();
  await loadJobs();
  await loadWorkers();
  await loadDlq();
  connectWebSocket();
  setInterval(() => {
    loadQueues();
    loadJobs();
    loadWorkers();
    loadDlq();
  }, 6000);
}

// ---------------- tabs ----------------
function switchTab(tab) {
  $$("#tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  $$(".tab-panel").forEach((p) => p.classList.remove("active"));
  $(`#tab-${tab}`).classList.add("active");
}

// ---------------- websocket (bonus: live updates) ----------------
function connectWebSocket() {
  try {
    ws = new WebSocket(Api.websocketUrl());
  } catch (e) {
    return scheduleWsReconnect();
  }
  ws.onopen = () => $("#conn-badge").className = "badge online", $("#conn-badge").textContent = "live";
  ws.onclose = () => { $("#conn-badge").className = "badge offline"; $("#conn-badge").textContent = "offline"; scheduleWsReconnect(); };
  ws.onerror = () => ws.close();
  ws.onmessage = (evt) => {
    try {
      const msg = JSON.parse(evt.data);
      if (msg.type === "dashboard_snapshot") applyOverviewSnapshot(msg.data);
    } catch (e) { /* ignore malformed frames */ }
  };
}
function scheduleWsReconnect() {
  setTimeout(() => { if (currentUser) connectWebSocket(); }, 3000);
}

function applyOverviewSnapshot(data) {
  const counts = data.status_counts || {};
  $("#stat-queued").textContent = (counts.queued || 0) + (counts.scheduled || 0) + (counts.retrying || 0);
  $("#stat-running").textContent = (counts.running || 0) + (counts.claimed || 0);
  $("#stat-completed").textContent = counts.completed || 0;
  $("#stat-dlq").textContent = data.dlq_pending || 0;

  $("#workers-mini").innerHTML = (data.workers || []).map((w) =>
    `<div class="mini-row"><span>${w.name}</span>${statusPill(w.status)}</div>`
  ).join("") || `<div class="mini-row"><span>No workers registered yet</span></div>`;

  $("#queues-mini").innerHTML = (data.queues || []).map((q) =>
    `<div class="mini-row"><span>${q.name}</span>${q.is_paused ? statusPill("cancelled") : statusPill("completed")}</div>`
  ).join("");

  const labels = (data.throughput_by_hour || []).map((r) => r.bucket);
  const values = (data.throughput_by_hour || []).map((r) => r.count);
  if (!throughputChart) {
    throughputChart = new Chart($("#throughput-chart"), {
      type: "bar",
      data: { labels, datasets: [{ label: "Completed jobs", data: values, backgroundColor: "#5b8cff" }] },
      options: { responsive: true, plugins: { legend: { display: false } }, scales: { y: { beginAtZero: true } } },
    });
  } else {
    throughputChart.data.labels = labels;
    throughputChart.data.datasets[0].data = values;
    throughputChart.update();
  }
}

async function refreshOverview() {
  try {
    const data = await Api.dashboardSummary();
    applyOverviewSnapshot(data);
  } catch (e) { console.warn("overview refresh failed", e); }
}

// ---------------- organizations / projects / queues ----------------
async function refreshOrgProjectQueueDropdowns() {
  allOrgs = await Api.listOrganizations();
  $("#project-org-select").innerHTML = allOrgs.map((o) => `<option value="${o.id}">${o.name}</option>`).join("")
    || `<option value="">(create an organization first)</option>`;

  allProjects = allOrgs.length ? await Api.listProjects() : [];
  const projectOptions = allProjects.map((p) => `<option value="${p.id}">${p.name}</option>`).join("")
    || `<option value="">(create a project first)</option>`;
  $("#queue-project-select").innerHTML = projectOptions;

  allQueues = await Api.listQueues();
  const queueOptions = allQueues.map((q) => `<option value="${q.id}">${q.name}</option>`).join("")
    || `<option value="">(create a queue first)</option>`;
  $("#job-queue-select").innerHTML = queueOptions;
  $("#jobs-filter-queue").innerHTML = `<option value="">All queues</option>` + queueOptions;
}

async function onCreateOrg(e) {
  e.preventDefault();
  const name = $("#org-name").value.trim();
  if (!name) return;
  await Api.createOrganization(name);
  $("#org-name").value = "";
  await refreshOrgProjectQueueDropdowns();
}

async function onCreateProject(e) {
  e.preventDefault();
  const orgId = $("#project-org-select").value;
  const name = $("#project-name").value.trim();
  if (!orgId || !name) return alert("Pick an organization and enter a project name.");
  await Api.createProject(name, orgId);
  $("#project-name").value = "";
  await refreshOrgProjectQueueDropdowns();
}

async function onCreateQueue(e) {
  e.preventDefault();
  const projectId = $("#queue-project-select").value;
  const name = $("#queue-name").value.trim();
  if (!projectId || !name) return alert("Pick a project and enter a queue name.");
  await Api.createQueue({
    project_id: projectId,
    name,
    priority: parseInt($("#queue-priority").value || "0", 10),
    concurrency_limit: parseInt($("#queue-concurrency").value || "4", 10),
    retry_policy: {
      strategy: $("#queue-strategy").value,
      max_retries: parseInt($("#queue-max-retries").value || "3", 10),
      base_delay_seconds: 5,
      max_delay_seconds: 3600,
    },
  });
  $("#queue-name").value = "";
  await refreshOrgProjectQueueDropdowns();
  await loadQueues();
}

async function loadQueues() {
  allQueues = await Api.listQueues();
  const rows = await Promise.all(allQueues.map(async (q) => {
    let stats;
    try { stats = await Api.queueStats(q.id); } catch { stats = {}; }
    return `<tr>
      <td>${q.name}</td>
      <td>${q.priority}</td>
      <td>${q.concurrency_limit}</td>
      <td>${q.is_paused ? statusPill("cancelled") + " paused" : statusPill("completed") + " active"}</td>
      <td>${stats.queued ?? "—"}</td>
      <td>${stats.running ?? "—"}</td>
      <td>${stats.completed ?? "—"}</td>
      <td>${stats.failed ?? "—"}</td>
      <td>${stats.dead_letter ?? "—"}</td>
      <td>${stats.avg_duration_ms ? Math.round(stats.avg_duration_ms) : "—"}</td>
      <td>
        ${q.is_paused
          ? `<button class="secondary small" onclick="resumeQueue('${q.id}')">Resume</button>`
          : `<button class="secondary small" onclick="pauseQueue('${q.id}')">Pause</button>`}
      </td>
    </tr>`;
  }));
  $("#queues-table-body").innerHTML = rows.join("") || `<tr><td colspan="11">No queues yet.</td></tr>`;
}
async function pauseQueue(id) { await Api.pauseQueue(id); await loadQueues(); }
async function resumeQueue(id) { await Api.resumeQueue(id); await loadQueues(); }

// ---------------- jobs ----------------
function onJobTypeChange() {
  const type = $("#job-type").value;
  $("#job-delay").classList.toggle("hidden-field", type !== "delayed");
  $("#job-run-at").classList.toggle("hidden-field", type !== "scheduled");
  $("#job-cron").classList.toggle("hidden-field", type !== "recurring");
  $("#job-batch-count").classList.toggle("hidden-field", type !== "batch");
}

async function onCreateJob(e) {
  e.preventDefault();
  const queueId = $("#job-queue-select").value;
  if (!queueId) return alert("Create a queue first.");
  const type = $("#job-type").value;
  let payload = {};
  try { payload = JSON.parse($("#job-payload").value || "{}"); } catch { return alert("Payload must be valid JSON."); }

  const body = { queue_id: queueId, name: $("#job-name").value.trim(), job_type: type, payload };
  if (type === "delayed") body.delay_seconds = parseFloat($("#job-delay").value || "5");
  if (type === "scheduled") body.run_at = new Date($("#job-run-at").value).toISOString();
  if (type === "recurring") body.cron_expression = $("#job-cron").value.trim();
  if (type === "batch") {
    const n = parseInt($("#job-batch-count").value || "3", 10);
    body.batch_payloads = Array.from({ length: n }, () => ({ ...payload }));
  }

  await Api.createJob(body);
  $("#job-name").value = "";
  await loadJobs();
}

async function loadJobs() {
  const queueId = $("#jobs-filter-queue").value;
  const status = $("#jobs-filter-status").value;
  const res = await Api.listJobs({ queueId, status, page: jobsPage, pageSize: 20 });
  $("#jobs-table-body").innerHTML = res.items.map((j) => `<tr onclick="openJobDetail('${j.id}')" style="cursor:pointer">
      <td>${j.name}</td>
      <td>${j.job_type}</td>
      <td>${statusPill(j.status)}</td>
      <td>${j.attempt_count}</td>
      <td>${fmtDate(j.created_at)}</td>
      <td onclick="event.stopPropagation()">
        ${["failed", "dead_letter", "cancelled"].includes(j.status) ? `<button class="secondary small" onclick="retryJob('${j.id}')">Retry</button>` : ""}
        ${!["completed", "cancelled", "dead_letter"].includes(j.status) ? `<button class="secondary small" onclick="cancelJob('${j.id}')">Cancel</button>` : ""}
      </td>
    </tr>`).join("") || `<tr><td colspan="6">No jobs match this filter.</td></tr>`;

  const totalPages = Math.max(1, Math.ceil(res.total / res.page_size));
  $("#jobs-pagination").innerHTML = `Page ${res.page} of ${totalPages} (${res.total} jobs)
    <button class="secondary small" ${res.page <= 1 ? "disabled" : ""} onclick="changeJobsPage(-1)">Prev</button>
    <button class="secondary small" ${res.page >= totalPages ? "disabled" : ""} onclick="changeJobsPage(1)">Next</button>`;
}
function changeJobsPage(delta) { jobsPage = Math.max(1, jobsPage + delta); loadJobs(); }

async function retryJob(id) { await Api.retryJob(id); await loadJobs(); }
async function cancelJob(id) { await Api.cancelJob(id); await loadJobs(); }

async function openJobDetail(id) {
  selectedJobId = id;
  const job = await Api.getJob(id);
  $("#job-detail-panel").style.display = "block";
  $("#job-detail-content").textContent = JSON.stringify(job, null, 2);
  $("#job-detail-panel").scrollIntoView({ behavior: "smooth" });
}

// ---------------- workers ----------------
async function loadWorkers() {
  const workers = await Api.listWorkers();
  $("#workers-table-body").innerHTML = workers.map((w) => `<tr>
      <td>${w.name}</td>
      <td>${statusPill(w.status)}</td>
      <td>${w.concurrency}</td>
      <td>${w.current_job_count}</td>
      <td>${fmtDate(w.started_at)}</td>
      <td>${fmtDate(w.last_heartbeat_at)}</td>
    </tr>`).join("") || `<tr><td colspan="6">No workers have registered yet. Start one with:<br><code>python -m worker.worker</code></td></tr>`;
}

// ---------------- DLQ ----------------
async function loadDlq() {
  const entries = await Api.listDlq();
  $("#dlq-table-body").innerHTML = entries.map((d) => `<tr>
      <td>${d.job_id.slice(0, 8)}…</td>
      <td>${(d.error_message || "").slice(0, 80)}</td>
      <td>${d.attempt_count}</td>
      <td>${fmtDate(d.moved_at)}</td>
      <td><button class="secondary small" onclick="retryJob('${d.job_id}')">Requeue</button></td>
    </tr>`).join("") || `<tr><td colspan="5">Dead Letter Queue is empty.</td></tr>`;
}
