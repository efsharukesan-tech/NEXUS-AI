const BASE = import.meta.env.VITE_API_URL || "http://127.0.0.1:8000/api";

async function request(path, options = {}) {
  const isForm = typeof FormData !== "undefined" && options.body instanceof FormData;
  const headers = isForm
    ? { ...(options.headers || {}) }
    : { "Content-Type": "application/json", ...(options.headers || {}) };
  let res;
  try {
    res = await fetch(BASE + path, { headers, ...options });
  } catch {
    throw new Error("Cannot reach the backend. Is it running on port 8000?");
  }
  if (!res.ok) {
    let msg = `Request failed (${res.status})`;
    try {
      const data = await res.json();
      if (typeof data.detail === "string") msg = data.detail;
      else if (Array.isArray(data.detail)) msg = data.detail[0]?.msg || msg;
    } catch {}
    throw new Error(msg);
  }
  return res.status === 204 ? null : res.json();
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
};
