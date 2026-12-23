# Phase 7 – Step 4: NEXUS MCP Server (Model Context Protocol)

Expose NEXUS AI's local memory, daily context and permission-gated automation tools to
external MCP clients (**VS Code, Claude Desktop, Cursor, Antigravity**) through the official
Model Context Protocol Python SDK. Transports are **stdio by default**; Streamable HTTP is
**opt-in, localhost-only and Bearer-protected**. Every tool reuses the existing NEXUS
services, validation and permission gate.

NEW files
- backend/requirements-phase7-step4.txt   pinned `mcp==2.4.0` (official MCP Python SDK v2)
- backend/app/mcp/__init__.py              package marker (safe to import without MCP SDK)
- backend/app/mcp/tools_adapter.py         transport-independent tool adapter (11 tools, JSON-safe, offline-testable)
- backend/app/mcp/server.py                MCPServer wiring: stdio entrypoint, tools, read-only resources, optional HTTP factory
- backend/app/mcp/client_configs.py        secret-free client catalog + copy-ready VS Code/Cursor/Claude Desktop snippets
- backend/app/routes/mcp.py                `GET /api/mcp/info`
- backend/tests/check_ai_step17.py         mocked offline tests, Scenarios A–G, 30 checks
- PHASE7-STEP4-README.md                   this document

UPDATED files
- backend/app/main.py                      mounts `mcp` API router; optional `/` mount of HTTP transport only when `NEXUS_MCP_HTTP_ENABLED=1`, with explicit mounted lifespan
- backend/app/services/observability_service.py  adds `"mcp"` to `EXECUTION_SOURCES`
- backend/app/routes/observability.py      adds `"mcp"` to `ExecutionSource` filter literal
- frontend/src/pages/Observability.jsx     adds MCP source badge + filter option (no new sidebar tab)
- backend/app/services/capture_service.py  adds `"mcp"` to capture `SOURCES`
- backend/app/schemas/capture.py           adds `"mcp"` to `CaptureSource`
- backend/app/services/knowledge_service.py raises internal `MAX_TOP_K` from `10` to `15` (existing `/api/knowledge/search` schema remains `1–10`)

UNTOUCHED
- backend/app/ai/openai_service.py, agent_service.py, workflow_graph.py, permissions.py
- start_nexus.bat, stop_nexus.bat, desktop/*
- All 372 existing offline tests (check_ai_step2.py–check_ai_step16.py)

## Install (pinned SDK v2)

Already installed in `backend/venv`; reproducible from the project root:

```powershell
.\backend\venv\Scripts\python.exe -m pip install -r .\backend\requirements-phase7-step4.txt
```

`mcp==2.4.0` installed cleanly on Python 3.14 with no downgrade or upgrade of existing
unrelated packages. The backend code relies only on the verified v2 API
(`mcp.server.mcpserver.MCPServer`, `@server.tool`, `@server.resource`,
`server.streamable_http_app(stateless_http=True, host="127.0.0.1")`).

## Transports

### stdio (default, always available)

```powershell
cd D:\NEXUS-AI\backend
.\venv\Scripts\python.exe -m app.mcp.server
```

- `stdout` carries **only JSON-RPC MCP protocol frames**; all logs are configured to `stderr`.
- Each tool call opens a short-lived SQLAlchemy session against the existing NEXUS SQLite
  database and lazily runs idempotent additive schema setup on first use.
- Importing `app.mcp.server` has no database side effects; schema setup only runs when a
  tool/resource is called or the stdio process starts.

### Streamable HTTP (opt-in, default OFF)

```powershell
$env:NEXUS_MCP_HTTP_ENABLED = '1'
```

- Endpoint: `POST /mcp` on the existing FastAPI app (`http://127.0.0.1:8000/mcp`), stateless MCP.
- **Default OFF:** unless the env value is exactly `"1"`, `/mcp` is not mounted and
  `create_mcp_http_app()` raises `MCPHttpDisabledError`.
- **Localhost only:** requests from non-local client hosts receive `403`.
- **Bearer auth:** reuses `remote_service.verify_bearer_token(...)` and existing mobile-pairing
  sessions. Missing, malformed, unknown, revoked or expired tokens receive `401` with
  `WWW-Authenticate: Bearer`.
- **No URL bearer / query token support** and no credentials are ever included in
  `/api/mcp/info` or client snippets.
- When mounted, `app.main` explicitly enters the mounted Starlette app's
  `router.lifespan_context(...)` so the Streamable HTTP session manager starts/stops with the
  FastAPI lifespan.

## Client Setup Snippets

`GET /api/mcp/info` returns the machine-resolved, copy-ready versions of these snippets under
`clients.<key>.json` / `snippets.<key>`. Replace nothing for local stdio usage; the command
points at `D:\NEXUS-AI\backend\venv\Scripts\python.exe`. No snippet contains an API key,
`.env` value, database URL or remote Bearer token.

### VS Code – `.vscode/mcp.json`

```json
{
  "servers": {
    "nexus-ai": {
      "type": "stdio",
      "command": "D:\\NEXUS-AI\\backend\\venv\\Scripts\\python.exe",
      "args": ["-m", "app.mcp.server"],
      "env": {
        "PYTHONPATH": "D:\\NEXUS-AI\\backend"
      }
    }
  }
}
```

### Cursor – `.cursor/mcp.json` (or `%USERPROFILE%\.cursor\mcp.json`)

```json
{
  "mcpServers": {
    "nexus-ai": {
      "command": "D:\\NEXUS-AI\\backend\\venv\\Scripts\\python.exe",
      "args": ["-m", "app.mcp.server"],
      "env": {
        "PYTHONPATH": "D:\\NEXUS-AI\\backend"
      }
    }
  }
}
```

### Claude Desktop – `claude_desktop_config.json`

Location on Windows: `%APPDATA%\Claude\claude_desktop_config.json`.

```json
{
  "mcpServers": {
    "nexus-ai": {
      "command": "D:\\NEXUS-AI\\backend\\venv\\Scripts\\python.exe",
      "args": ["-m", "app.mcp.server"],
      "env": {
        "PYTHONPATH": "D:\\NEXUS-AI\\backend"
      }
    }
  }
}
```

### Optional Streamable HTTP client (only when explicitly enabled)

Start the backend with `NEXUS_MCP_HTTP_ENABLED=1`, pair a mobile/remote session as usual, and
supply that session token as a Bearer header (placeholder shown, never commit a real token):

```json
{
  "mcpServers": {
    "nexus-ai-http": {
      "url": "http://127.0.0.1:8000/mcp",
      "headers": {
        "Authorization": "Bearer YOUR_REMOTE_SESSION_TOKEN"
      }
    }
  }
}
```

Restart the MCP client after changing its config. Antigravity and other MCP-capable clients
that support stdio servers can use the same `command`, `args` and `env` fields.

## Tool Catalog

All tool handlers return JSON-safe values. Read-only tools only query NEXUS's own SQLite tables
and existing safe summaries.

| Tool | Tier | Behavior |
| --- | --- | --- |
| `get_daily_briefing` | read-only | Offline daily briefing snapshot: pending tasks, next/today schedules, overdue/today reminders, unacknowledged alert count. |
| `search_knowledge(query, top_k=5)` | read-only | Local BM25/RAG search; returns titles, snippets, citations and scores. `top_k` is clamped to **1–15**. |
| `list_captures(q="", kind="", limit=20)` | read-only | Active (**non-archived**) captures only, with keyword/kind filters, counts and limit (`1–100`). |
| `list_reminders(include_done=false)` | read-only | Open reminders by default (done excluded unless requested) plus `due_count`. |
| `get_system_alerts(unacknowledged_only=true)` | read-only | Latest health metrics snapshot plus watchdog alerts; unacknowledged only by default. |
| `list_routines()` | read-only | Saved routines with `step_count` and `max_permission_level` (raw step arguments omitted). |
| `list_pending_organizer_previews()` | read-only | Only `status="preview"` organizer runs; never applied/undone history. |
| `create_capture(content, kind="", title="", tags=None)` | safe write | Reuses capture validation/classification, **http/https-only URL safety**, automatic `#tag` extraction, RAG auto-indexing, `source="mcp"`. Unsafe schemes (`javascript:`, `file:`, `data:`, …) are rejected before storage/indexing. |
| `create_reminder(title, due_at, repeat="none", notes="")` | safe write | Reuses the existing quick-time parser (`+15m`, `+2h`, `today HH:MM`, `tomorrow HH:MM`, ISO) and repeat validation (`none`, `daily`, `weekdays`). |
| `create_organizer_preview(source_dir)` | safe write | Strictly **read-only dry-run** preview using existing protected-path guards (`OrganizerError` for disallowed paths). Never moves, renames, overwrites or deletes files. |
| `run_safe_tool(tool_name, args)` | permission-gated | Runs through existing `app.automation.permissions.check_permission(...)`; see permission gate below. |

### Read-Only Resources

- `nexus://briefing/today`
- `nexus://captures/recent`
- `nexus://reminders/upcoming`
- `nexus://alerts/open`
- `nexus://routines/catalog`
- `nexus://organizer/previews`

Resources return the same safe JSON summaries as the read-only tools; they never expose raw
filesystem contents, `.env` values or credentials.

## Permission Gate for `run_safe_tool`

`run_safe_tool` keeps the existing 3-level NEXUS gate intact and never bypasses approvals:

| Level | MCP behavior |
| --- | --- |
| **Level 1 – `LEVEL_1_SAFE`** | Arguments are validated with the existing `ToolCatalog` (`extra="forbid"`). On success the tool runs once through `automation.executor.execute_action(...)` with `confirmed=False` (logging an `AutomationLog` row) and an Observability trace with `source="mcp"` is written. Invalid arguments return `status="invalid_arguments"` with zero execution calls. |
| **Level 2 – `LEVEL_2_CONFIRMATION`** | **NEVER executed.** Returns `status="awaiting_approval"`, `executed=false`, `requires_confirmation=true`, `approval_route="/mobile"` and directs the user to approve/reject in the NEXUS AI desktop UI (Approvals) or `/mobile`. No `AutomationLog` row and zero executor/tool calls. |
| **Level 3 – `LEVEL_3_RESTRICTED` / unknown** | **NEVER executed.** Returns `status="blocked"`, `executed=false`, with zero executor/tool calls and no `AutomationLog` row. |

Every `run_safe_tool` call records an `AgentWorkflow` + `AgentWorkflowStep` trace in
Observability with `source="mcp"` (completed, failed, paused-for-approval or blocked).

Example response for a Level 2 action:

```json
{
  "success": false,
  "tool_name": "create_folder",
  "status": "awaiting_approval",
  "permission_level": "LEVEL_2_CONFIRMATION",
  "requires_confirmation": true,
  "executed": false,
  "approval_route": "/mobile",
  "message": "Action 'create_folder' requires user confirmation and was NOT executed by MCP. Open the NEXUS AI desktop app or the /mobile approvals view to review and approve it."
}
```

## Observability

- `observability_service.EXECUTION_SOURCES` and the `/api/observability/executions` `source`
  query filter now accept `"mcp"`.
- The Observability page shows an **MCP** source badge and an **MCP** dropdown filter; no new
  sidebar tab was added.
- `list_routines` / `run_safe_tool` never expose API keys, Groq keys, `.env` values, remote
  Bearer tokens, raw passwords or arbitrary disk contents.

## Sensitive Data Hygiene

- `/api/mcp/info` is read-only and never reads or returns `.env` secrets, API keys, database
  URLs or remote Bearer tokens.
- Client snippets contain only the local venv Python command, `-m app.mcp.server` and
  `PYTHONPATH` pointing at the backend folder.
- stdio logs are stderr-only, keeping stdout protocol-clean.
- The organizer tool reuses existing protected-path guards and only creates a dry-run plan.
- Capture URL handling accepts `http://`/`https://` only.

## Verification

Run from the project root:

```powershell
$env:NEXUS_REMINDERS_ENABLED='0'; $env:NEXUS_REMINDERS_TOAST='0'
$env:NEXUS_WATCHDOG_ENABLED='0'; $env:NEXUS_WATCHDOG_TOAST='0'
$env:NEXUS_SCHEDULER_ENABLED='0'
$env:NEXUS_TRIGGERS_ENABLED='0'; $env:NEXUS_TRIGGERS_TOAST='0'
$env:NEXUS_MCP_HTTP_ENABLED='0'
foreach ($n in 2..17) { .\backend\venv\Scripts\python.exe "backend/tests/check_ai_step$n.py" }
npm --prefix frontend run build
```

Expected: all step suites exit `0` (**402 total checks** = prior 372 + new 30 in
`check_ai_step17.py`) and the Vite production build succeeds.

`check_ai_step17.py` covers:
- **A:** additive idempotent schema init preserving existing rows.
- **B:** all seven read-only tools, RAG citations, `top_k` clamping, active-only captures, reminder due count, alert filtering, routine max permission level, preview-only organizer runs.
- **C:** `create_capture` URL safety/RAG sync, reminder parser/validation, read-only organizer preview and protected-path rejection.
- **D:** `run_safe_tool` Level 1/2/3 behavior, `AutomationLog`, Observability `source="mcp"` filters/API/UI.
- **E:** HTTP transport default OFF, `401` Bearer challenge, valid localhost token success, non-local `403`.
- **F:** `/api/mcp/info` catalog, valid JSON client snippets pointing at venv Python, sentinel secret-leak checks.
- **G:** official SDK stdio initialize/tools/resources/tool calls against a **temporary** SQLite database (never the real `database/nexus.db`).
