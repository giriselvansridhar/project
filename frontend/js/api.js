/**
 * Thin fetch wrapper around the REST API. Keeps token/base-URL in
 * localStorage so a page refresh doesn't log the user out.
 */
const Api = {
  base() {
    return localStorage.getItem("api_base") || "http://127.0.0.1:8000";
  },
  setBase(url) {
    localStorage.setItem("api_base", url);
  },
  token() {
    return localStorage.getItem("access_token");
  },
  setToken(t) {
    localStorage.setItem("access_token", t);
  },
  clearToken() {
    localStorage.removeItem("access_token");
  },

  async request(method, path, { json, form, auth = true } = {}) {
    const headers = {};
    if (auth && this.token()) headers["Authorization"] = `Bearer ${this.token()}`;
    let body;
    if (json !== undefined) {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(json);
    } else if (form !== undefined) {
      headers["Content-Type"] = "application/x-www-form-urlencoded";
      body = form;
    }
    const res = await fetch(`${this.base()}${path}`, { method, headers, body });
    if (res.status === 204) return null;
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const message = data.detail ? (Array.isArray(data.detail) ? JSON.stringify(data.detail) : data.detail) : `HTTP ${res.status}`;
      throw new Error(message);
    }
    return data;
  },

  get(path) { return this.request("GET", path); },
  post(path, json) { return this.request("POST", path, { json }); },
  patch(path, json) { return this.request("PATCH", path, { json }); },

  register(full_name, email, password) {
    return this.request("POST", "/auth/register", { json: { full_name, email, password }, auth: false });
  },
  async login(email, password) {
    const form = `username=${encodeURIComponent(email)}&password=${encodeURIComponent(password)}`;
    const data = await this.request("POST", "/auth/login", { form, auth: false });
    this.setToken(data.access_token);
    return data;
  },
  me() { return this.get("/auth/me"); },

  listOrganizations() { return this.get("/organizations"); },
  createOrganization(name) { return this.post("/organizations", { name }); },

  listProjects(organizationId) {
    const q = organizationId ? `?organization_id=${organizationId}` : "";
    return this.get(`/projects${q}`);
  },
  createProject(name, organization_id) { return this.post("/projects", { name, organization_id }); },

  listQueues(projectId) {
    const q = projectId ? `?project_id=${projectId}` : "";
    return this.get(`/queues${q}`);
  },
  createQueue(payload) { return this.post("/queues", payload); },
  queueStats(queueId) { return this.get(`/queues/${queueId}/stats`); },
  pauseQueue(queueId) { return this.post(`/queues/${queueId}/pause`); },
  resumeQueue(queueId) { return this.post(`/queues/${queueId}/resume`); },

  listJobs({ queueId, status, page = 1, pageSize = 20 } = {}) {
    const params = new URLSearchParams();
    if (queueId) params.set("queue_id", queueId);
    if (status) params.set("status", status);
    params.set("page", page);
    params.set("page_size", pageSize);
    return this.get(`/jobs?${params.toString()}`);
  },
  getJob(jobId) { return this.get(`/jobs/${jobId}`); },
  createJob(payload) { return this.post("/jobs", payload); },
  retryJob(jobId) { return this.post(`/jobs/${jobId}/retry`); },
  cancelJob(jobId) { return this.post(`/jobs/${jobId}/cancel`); },
  listDlq(queueId) {
    const q = queueId ? `?queue_id=${queueId}` : "";
    return this.get(`/jobs/dlq/list${q}`);
  },

  listWorkers() { return this.get("/workers"); },
  dashboardSummary() { return this.get("/dashboard/summary"); },

  websocketUrl() {
    return this.base().replace(/^http/, "ws") + "/ws/live";
  },
};
