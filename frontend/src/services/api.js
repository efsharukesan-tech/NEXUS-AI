function resolveApiBase() {
  if (import.meta.env.VITE_API_URL) return import.meta.env.VITE_API_URL;
  if (typeof window !== "undefined") {
    const host = window.location.hostname;
    if (host && host !== "127.0.0.1" && host !== "localhost") {
      return `http://${host}:8000/api`;
    }
  }
  return "http://127.0.0.1:8000/api";
}

const BASE = resolveApiBase();

async function request(path, options = {}) {
  const isForm = typeof FormData !== "undefined" && options.body instanceof FormData;
  const headers = isForm
    ? { ...(options.headers || {}) }
    : { "Content-Type": "application/json", ...(options.headers || {}) };
  let res;
  try {
    res = await fetch(BASE + path, { ...options, headers });
  } catch {
    throw new Error("Cannot reach the backend. Is it running on port 8000?");
  }
  if (!res.ok) {
    let msg = `Request failed (${res.status})`;
    let data = null;
    try {
      data = await res.json();
      if (typeof data.detail === "string") msg = data.detail;
      else if (Array.isArray(data.detail)) msg = data.detail[0]?.msg || msg;
    } catch {}
    const err = new Error(msg);
    err.status = res.status;
    err.data = data;
    throw err;
  }
  return res.status === 204 ? null : res.json();
}

function bearerHeaders(token) {
  return { Authorization: `Bearer ${token}` };
}

export const api = {
  health: () => request("/health"),
  status: () => request("/system/status"),
  tasks: () => request("/tasks"),
  addTask: (title) => request("/tasks", { method: "POST", body: JSON.stringify({ title }) }),
  updateTask: (id, changes) =>
    request(`/tasks/${id}`, { method: "PATCH", body: JSON.stringify(changes) }),
  deleteTask: (id) => request(`/tasks/${id}`, { method: "DELETE" }),
  history: () => request("/chat/history"),
  sendMessage: (message) => request("/chat", { method: "POST", body: JSON.stringify({ message }) }),

  // ---- Phase 3: AI agent ----
  agent: (message, conversationId = "default") =>
    request("/ai/agent", {
      method: "POST",
      body: JSON.stringify({ message, conversation_id: conversationId }),
    }),
  agentConfirm: (confirmationId, confirmed) =>
    request("/ai/agent/confirm", {
      method: "POST",
      body: JSON.stringify({ confirmation_id: confirmationId, confirmed }),
    }),
  agentHistory: (conversationId = "default") =>
    request(`/ai/agent/history?conversation_id=${encodeURIComponent(conversationId)}`),
  agentClear: (conversationId = "default") =>
    request(`/ai/agent/history?conversation_id=${encodeURIComponent(conversationId)}`, { method: "DELETE" }),

  // ---- Phase 3 Step 4: long-term memory ----
  memories: () => request("/ai/memories"),
  addMemory: (category, content) =>
    request("/ai/memories", { method: "POST", body: JSON.stringify({ category, content }) }),
  deleteMemory: (id) => request(`/ai/memories/${id}`, { method: "DELETE" }),

  // ---- Phase 4 Step 3: Smart Routines ----
  routines: () => request("/routines"),
  routineTools: () => request("/routines/tools"),
  createRoutine: (data) =>
    request("/routines", { method: "POST", body: JSON.stringify(data) }),
  updateRoutine: (id, data) =>
    request(`/routines/${id}`, { method: "PUT", body: JSON.stringify(data) }),
  deleteRoutine: (id) => request(`/routines/${id}`, { method: "DELETE" }),
  runRoutine: (id) => request(`/routines/${id}/run`, { method: "POST" }),
  routineExecution: (executionId) =>
    request(`/routines/executions/${encodeURIComponent(executionId)}`),
  routineExecutions: (limit = 10) => request(`/routines/executions?limit=${limit}`),

  // ---- Phase 5 Step 1: observability + Safe Replay ----
  observabilitySummary: () => request("/observability/summary"),
  observabilityExecutions: ({ status = "", source = "", tool_name = "", limit = 50 } = {}) => {
    const params = new URLSearchParams();
    if (status) params.set("status", status);
    if (source) params.set("source", source);
    if (tool_name) params.set("tool_name", tool_name);
    if (limit) params.set("limit", limit);
    const query = params.toString();
    return request(`/observability/executions${query ? `?${query}` : ""}`);
  },
  observabilityExecution: (executionId) =>
    request(`/observability/executions/${encodeURIComponent(executionId)}`),
  replayExecution: (executionId) =>
    request(`/observability/executions/${encodeURIComponent(executionId)}/replay`, { method: "POST" }),

  // ---- Phase 5 Step 2: local knowledge base (RAG) ----
  knowledgeDocuments: () => request("/knowledge/documents"),
  ingestKnowledgeText: (data) =>
    request("/knowledge/ingest/text", { method: "POST", body: JSON.stringify(data) }),
  ingestKnowledgeUpload: (file, title) => {
    const form = new FormData();
    form.append("file", file);
    if (title && title.trim()) form.append("title", title.trim());
    return request("/knowledge/ingest/upload", { method: "POST", body: form });
  },
  deleteKnowledgeDocument: (id) => request(`/knowledge/documents/${id}`, { method: "DELETE" }),
  searchKnowledge: (query, topK = 4) =>
    request("/knowledge/search", {
      method: "POST",
      body: JSON.stringify({ query, top_k: topK }),
    }),

  // ---- Phase 5 Step 3: secure LAN mobile remote control ----
  remoteInfo: () => request("/remote/info"),
  remotePairStart: () => request("/remote/pair/start", { method: "POST" }),
  remoteSessions: () => request("/remote/sessions"),
  remoteRevokeSession: (sessionId) =>
    request(`/remote/sessions/${sessionId}`, { method: "DELETE" }),
  remoteRevokeAll: () => request("/remote/sessions/revoke-all", { method: "POST" }),

  remotePairVerify: (code, deviceName) =>
    request("/remote/pair/verify", {
      method: "POST",
      body: JSON.stringify({ code, device_name: deviceName }),
    }),
  remoteStatus: (token) =>
    request("/remote/status", { headers: bearerHeaders(token) }),
  remoteRunRoutine: (token, routineId) =>
    request(`/remote/routines/${routineId}/run`, {
      method: "POST",
      headers: bearerHeaders(token),
    }),
  remoteChat: (token, message) =>
    request("/remote/chat", {
      method: "POST",
      headers: bearerHeaders(token),
      body: JSON.stringify({ message }),
    }),
  remoteConfirm: (token, confirmationId, confirmed) =>
    request("/remote/confirm", {
      method: "POST",
      headers: bearerHeaders(token),
      body: JSON.stringify({ confirmation_id: confirmationId, confirmed }),
    }),
  remoteCapture: (token, data) =>
    request("/remote/capture", {
      method: "POST",
      headers: bearerHeaders(token),
      body: JSON.stringify(data),
    }),

  // ---- Phase 6 Step 1: automated background routine scheduler ----
  schedules: () => request("/schedules"),
  createSchedule: (data) =>
    request("/schedules", { method: "POST", body: JSON.stringify(data) }),
  updateSchedule: (id, data) =>
    request(`/schedules/${id}`, { method: "PATCH", body: JSON.stringify(data) }),
  runScheduleNow: (id) =>
    request(`/schedules/${id}/run-now`, { method: "POST" }),
  deleteSchedule: (id) =>
    request(`/schedules/${id}`, { method: "DELETE" }),

  // ---- Phase 6 Step 2: proactive system alerts & watchdog ----
  alertRules: () => request("/alerts/rules"),
  updateAlertRule: (id, data) =>
    request(`/alerts/rules/${id}`, { method: "PATCH", body: JSON.stringify(data) }),
  alertEvents: ({ unacknowledgedOnly = false, limit = 50 } = {}) => {
    const params = new URLSearchParams();
    if (unacknowledgedOnly) params.set("unacknowledged_only", "true");
    if (limit) params.set("limit", String(limit));
    const q = params.toString();
    return request(`/alerts/events${q ? `?${q}` : ""}`);
  },
  acknowledgeAlert: (id) =>
    request(`/alerts/events/${id}/acknowledge`, { method: "POST" }),
  acknowledgeAllAlerts: () =>
    request("/alerts/events/acknowledge-all", { method: "POST" }),
  checkAlertsNow: () =>
    request("/alerts/check-now", { method: "POST" }),

  // ---- Phase 6 Step 4: smart file auto-organizer ----
  organizerDefaults: () => request("/organizer/defaults"),
  organizerRules: () => request("/organizer/rules"),
  createOrganizerRule: (data) =>
    request("/organizer/rules", { method: "POST", body: JSON.stringify(data) }),
  updateOrganizerRule: (id, data) =>
    request(`/organizer/rules/${id}`, { method: "PATCH", body: JSON.stringify(data) }),
  deleteOrganizerRule: (id) => request(`/organizer/rules/${id}`, { method: "DELETE" }),
  organizerPreview: (data) =>
    request("/organizer/preview", { method: "POST", body: JSON.stringify(data) }),
  organizerRuns: (limit = 25) => request(`/organizer/runs?limit=${limit}`),
  organizerRun: (id) => request(`/organizer/runs/${id}`),
  applyOrganizerRun: (id) =>
    request(`/organizer/runs/${id}/apply`, { method: "POST", body: JSON.stringify({ confirm: true }) }),
  undoOrganizerRun: (id) =>
    request(`/organizer/runs/${id}/undo`, { method: "POST", body: JSON.stringify({ confirm: true }) }),

  // ---- Phase 7 Step 1: smart reminders & daily briefing ----
  reminders: ({ status = "", includeDone = false } = {}) => {
    const params = new URLSearchParams();
    if (status) params.set("status", status);
    if (includeDone) params.set("include_done", "true");
    const q = params.toString();
    return request(`/reminders${q ? `?${q}` : ""}`);
  },
  createReminder: (data) =>
    request("/reminders", { method: "POST", body: JSON.stringify(data) }),
  updateReminder: (id, data) =>
    request(`/reminders/${id}`, { method: "PATCH", body: JSON.stringify(data) }),
  completeReminder: (id) =>
    request(`/reminders/${id}/complete`, { method: "POST" }),
  snoozeReminder: (id, minutes = 15) =>
    request(`/reminders/${id}/snooze`, {
      method: "POST",
      body: JSON.stringify({ minutes }),
    }),
  deleteReminder: (id) =>
    request(`/reminders/${id}`, { method: "DELETE" }),
  briefing: () => request("/briefing"),

  // ---- Phase 7 Step 2: quick capture inbox (auto-indexed into local RAG) ----
  captures: ({ q = "", kind = "", tag = "", includeArchived = false } = {}) => {
    const params = new URLSearchParams();
    if (q) params.set("q", q);
    if (kind) params.set("kind", kind);
    if (tag) params.set("tag", tag);
    if (includeArchived) params.set("include_archived", "true");
    const query = params.toString();
    return request(`/captures${query ? `?${query}` : ""}`);
  },
  createCapture: (data) =>
    request("/captures", { method: "POST", body: JSON.stringify(data) }),
  updateCapture: (id, data) =>
    request(`/captures/${id}`, { method: "PATCH", body: JSON.stringify(data) }),
  deleteCapture: (id) => request(`/captures/${id}`, { method: "DELETE" }),

  // ---- Phase 7 Step 3: event-driven trigger chains ----
  triggers: () => request("/triggers"),
  createTrigger: (data) =>
    request("/triggers", { method: "POST", body: JSON.stringify(data) }),
  updateTrigger: (id, data) =>
    request(`/triggers/${id}`, { method: "PATCH", body: JSON.stringify(data) }),
  deleteTrigger: (id) => request(`/triggers/${id}`, { method: "DELETE" }),
  triggerExecutions: ({ chainId = "", status = "", limit = 50 } = {}) => {
    const params = new URLSearchParams();
    if (chainId) params.set("chain_id", String(chainId));
    if (status) params.set("status", status);
    if (limit) params.set("limit", String(limit));
    const q = params.toString();
    return request(`/triggers/executions${q ? `?${q}` : ""}`);
  },
  testFireTrigger: (id, data = { payload: {}, dry_run: true, confirm: false }) =>
    request(`/triggers/${id}/test-fire`, { method: "POST", body: JSON.stringify(data) }),
  evaluateTriggerFolders: () =>
    request("/triggers/evaluate-folders", { method: "POST" }),
  remoteApplyOrganizerRun: (token, runId) =>
    request(`/remote/organizer/runs/${runId}/apply`, {
      method: "POST",
      headers: bearerHeaders(token),
      body: JSON.stringify({ confirm: true }),
    }),

  // ---- Phase 7 Step 5: agent failure-attribution & regression eval harness ----
  evalCases: ({ category = "", tag = "" } = {}) => {
    const params = new URLSearchParams();
    if (category) params.set("category", category);
    if (tag) params.set("tag", tag);
    const q = params.toString();
    return request(`/evals/cases${q ? `?${q}` : ""}`);
  },
  evalRuns: (limit = 25) => request(`/evals/runs?limit=${limit}`),
  evalRun: (id) => request(`/evals/runs/${id}`),
  runEval: (data = {}) =>
    request("/evals/run", { method: "POST", body: JSON.stringify(data) }),
  compareEvals: (baselineId, candidateId) =>
    request(
      `/evals/compare?baseline_id=${encodeURIComponent(baselineId)}&candidate_id=${encodeURIComponent(candidateId)}`
    ),
  attributeTrace: (traceId) =>
    request(`/evals/traces/${encodeURIComponent(traceId)}/attribute`, { method: "POST" }),

  // ---- Phase 7 Step 6: opt-in smart clipboard & error watchman ----
  clipboardSettings: () => request("/clipboard/settings"),
  updateClipboardSettings: (data) =>
    request("/clipboard/settings", { method: "PATCH", body: JSON.stringify(data) }),
  analyzeClipboard: (data) =>
    request("/clipboard/analyze", { method: "POST", body: JSON.stringify(data) }),
  clipboardEvents: ({ kind = "", status = "", includeDismissed = false, limit = 50 } = {}) => {
    const params = new URLSearchParams();
    if (kind) params.set("kind", kind);
    if (status) params.set("status", status);
    if (includeDismissed) params.set("include_dismissed", "true");
    if (limit) params.set("limit", String(limit));
    const q = params.toString();
    return request(`/clipboard/events${q ? `?${q}` : ""}`);
  },
  formatClipboardEventJson: (id) =>
    request(`/clipboard/events/${id}/format-json`, { method: "POST" }),
  saveClipboardEventInbox: (id) =>
    request(`/clipboard/events/${id}/save-inbox`, { method: "POST" }),
  diagnoseClipboardEvent: (id) =>
    request(`/clipboard/events/${id}/diagnose`, { method: "POST" }),
  dismissClipboardEvent: (id) =>
    request(`/clipboard/events/${id}/dismiss`, { method: "POST" }),
  deleteClipboardEvent: (id) =>
    request(`/clipboard/events/${id}`, { method: "DELETE" }),
  purgeClipboardEvents: () => request("/clipboard/purge", { method: "POST" }),

  // ---- Phase 8 Step 2: temporal personal memory graph ----
  memoryFacts: ({ status = "active", subject = "", entityType = "", tag = "", q = "", limit = 50 } = {}) => {
    const params = new URLSearchParams();
    if (status) params.set("status", status);
    if (subject) params.set("subject", subject);
    if (entityType) params.set("entity_type", entityType);
    if (tag) params.set("tag", tag);
    if (q) params.set("q", q);
    if (limit) params.set("limit", String(limit));
    const query = params.toString();
    return request(`/memory/facts${query ? `?${query}` : ""}`);
  },
  createMemoryFact: (data) =>
    request("/memory/facts", { method: "POST", body: JSON.stringify(data) }),
  retractMemoryFact: (id, reason = "") =>
    request(`/memory/facts/${id}/retract`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),
  memoryAsOf: ({ at, q = "", subject = "", limit = 50 }) => {
    const params = new URLSearchParams();
    params.set("at", at);
    if (q) params.set("q", q);
    if (subject) params.set("subject", subject);
    if (limit) params.set("limit", String(limit));
    return request(`/memory/as-of?${params.toString()}`);
  },
  memoryTimeline: ({ subject = "", predicate = "", factId = null } = {}) => {
    const params = new URLSearchParams();
    if (subject) params.set("subject", subject);
    if (predicate) params.set("predicate", predicate);
    if (factId !== null && factId !== undefined) params.set("fact_id", String(factId));
    const query = params.toString();
    return request(`/memory/timeline${query ? `?${query}` : ""}`);
  },
  memoryGraph: (subject = "") =>
    request(`/memory/graph${subject ? `?subject=${encodeURIComponent(subject)}` : ""}`),
  extractMemory: (text) =>
    request("/memory/extract", { method: "POST", body: JSON.stringify({ text }) }),
  ingestMemoryCapture: (captureId, data = { apply: false, supersede_existing: false }) =>
    request(`/memory/ingest-capture/${captureId}`, {
      method: "POST",
      body: JSON.stringify(data),
    }),
};
