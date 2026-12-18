# Phase 5 – Step 1: Agent Observability, Evaluation & Replay

See what every AI execution did, how reliable each tool is, and safely re-run a recorded
automation with one click. Every chat, routine and replay run now records per-step timing,
normalized outcome, permission level, approval state and error details in the existing SQLite
workflow tables. The new Observability tab shows KPIs, a Tool Reliability table, filterable
Execution Traces with expandable step timelines, and Safe Replay — which always goes back
through the same LangGraph workflow and permission gate (Level 1 runs, Level 2 pauses for the
existing approval card, Level 3 is blocked).

NEW files
- backend/app/services/observability_service.py  summary math, filters, trace view, replay-step extraction
- backend/app/schemas/observability.py           API response shapes
- backend/app/routes/observability.py            /api/observability endpoints
- backend/tests/check_ai_step7.py                offline test, Scenarios A-C, 26 checks
- frontend/src/pages/Observability.jsx           the Observability tab (KPIs, Tool Reliability, traces, Safe Replay)

UPDATED files (back up first)
- backend/app/models/agent_workflow.py     telemetry columns on workflows and workflow steps
- backend/app/ai/workflow_store.py         non-destructive ALTER TABLE migration + telemetry read/write
- backend/app/ai/workflow_state.py         replay fields + permission level normalization helper
- backend/app/ai/workflow_graph.py         latency/permission/approval/error recording; replay mode
- backend/app/ai/agent_service.py          start_replay()
- backend/app/main.py                      registers the observability router
- frontend/src/App.jsx                     mounts <Observability /> on the new tab
- frontend/src/components/Sidebar.jsx      "Observability" nav item
- frontend/src/services/api.js             observability + replay API calls

NOT touched: openai_service.py (Groq URL, model name, API key), permissions.py, executor.py,
tool_schemas.py, tool names/arguments, memory, voice, Smart Routines, plans, LangGraph pause/resume,
the existing /api/ai/agent/confirm contract, and every other existing endpoint or page.

## 1. Nothing to install
No new dependencies. Observability reads the workflow tables that already exist; telemetry is
stored in SQLite on the same database. Python 3.14 on Windows 11 is what this was tested on.

## 2. Run the offline tests (no internet, no Groq key, no real app launch)
    cd NEXUS-AI\backend
    .\venv\Scripts\python.exe tests\check_ai_step2.py
    .\venv\Scripts\python.exe tests\check_ai_step3.py
    .\venv\Scripts\python.exe tests\check_ai_step4.py
    .\venv\Scripts\python.exe tests\check_ai_step5.py
    .\venv\Scripts\python.exe tests\check_ai_step6.py
    .\venv\Scripts\python.exe tests\check_ai_step7.py

step2-step6 must stay at 27 + 19 + 30 + 30 + 27 = 133 checks, and step7 adds 26:
    A  non-destructive migration + telemetry for chat/routine/failed/pause/cancel/block
    B  summary calculations, tool reliability, execution filters and trace detail
    C  Safe Replay: lineage, no model call, Level 1/2/3 enforcement, existing approvals
Each prints PASS/FAIL lines and ends with ALL PASSED, exit code 0.

Frontend build check:
    cd NEXUS-AI\frontend
    npm run build

Start the app as usual:
    cd NEXUS-AI\backend ; .\venv\Scripts\python.exe -m uvicorn app.main:app --reload
    cd NEXUS-AI\frontend ; npm run dev

## 3. Try it for real
1. Open the Observability tab in the sidebar. The KPI cards show Success rate, Total runs,
   Avg latency and Approvals / Blocks.
2. The Tool Reliability table lists every tool that executed, with Runs, Failures, Success rate
   and Avg latency (none of your tool schemas or names changed).
3. Run a chat request or a Smart Routine, then open Observability. The new execution appears at
   the top of Execution Traces with a Chat / Routine / Replay source badge.
4. Click a row to expand the step timeline: each step shows its tool, status, permission level
   (L1 safe / L2 approval / L3 restricted), approval state, latency, arguments and any error.
5. Filter by Status, Source and Tool (they combine). Rows are newest-first.
6. Click Safe Replay on a completed or failed run. A new execution starting with `replay_` is
   created and linked to the original; the original execution is never modified.
   - Level 1 steps run immediately and finish on their own.
   - A Level 2 step pauses the replay just like a chat request and shows the inline approval
     card. Approve uses the same one-time /api/ai/agent/confirm endpoint and the replay
     continues; Cancel stops the replay and marks the step cancelled/rejected.
   - Level 3 steps stay blocked, even if they were somehow recorded before.
   - Replay makes zero model calls and never runs internal memory/routine-control tools.
7. Start a Level 2 chat request and leave it paused. The run shows as "Paused for approval"
   with its inline approval card. You can approve/cancel it from the Observability tab too.
8. Paused, running, unknown or step-less executions cannot be replayed (409 / 404).
9. If a tool's permission became stricter since the original run, replay re-validates it and
   blocks it instead of bypassing the gate.

## What is guaranteed
- Replay uses the exact same LangGraph workflow, ToolCatalog validation, executor permission
  gate and approval store as chat and routines. There is no second executor.
- Level 1 auto-runs, Level 2 always pauses for a fresh approval (the original approval token
  cannot be reused), Level 3 is always blocked and never executed.
- Replay records its own new execution (`source='replay'`) with `replayed_from_execution_id`;
  the original workflow rows and steps are left untouched.
- Internal tools (save_memory, list_memories, delete_memory, list_routines, run_routine) are
  never replayed; only recorded automation tool steps are.
- Telemetry is additive: existing receipt `status` values and the existing approval/resume
  behavior are unchanged, so earlier tests and pending approvals keep working.
- The migration is add-column only and idempotent. No rows are dropped; pre-existing routine
  workflows are marked `source='routine'`, other old workflows default to `source='chat'`.

## Database
Existing tables gain nullable columns (no new tables):
    agent_workflows       + source, replayed_from_execution_id, duration_ms, error_message
    agent_workflow_steps  + telemetry_status, duration_ms, permission_level,
                            approval_required, approval_granted, approval_rejected, error_message
The migration runs at startup, is idempotent, and preserves every existing row and pending
approval. Normalized statuses are: completed / failed / paused_for_approval / cancelled /
blocked (plus running while in progress).

## API
    GET  /api/observability/summary
         total_executions, completed_executions, success_rate, avg_workflow_duration_ms,
         approvals_required, approvals_approved, approvals_cancelled, level3_blocked,
         tools[] (tool_name, calls, failures, success_rate, avg_latency_ms)
    GET  /api/observability/executions?status=&source=&tool_name=&limit=50
         newest-first execution list, each with its full step timeline
    GET  /api/observability/executions/{execution_id}
         one execution with steps and pending_action (if paused)
    POST /api/observability/executions/{execution_id}/replay
         starts a new Safe Replay execution; returns the new execution view (200).
         404 unknown execution, 409 not replayable (active/paused/no steps)

Errors are plain-string `detail` with 404/409 as appropriate; invalid filter values are 422.

## Rollback
    cd NEXUS-AI
    git checkout -- backend/app/models/agent_workflow.py backend/app/ai/workflow_store.py ^
                  backend/app/ai/workflow_graph.py backend/app/ai/workflow_state.py ^
                  backend/app/ai/agent_service.py backend/app/main.py ^
                  frontend/src/App.jsx frontend/src/components/Sidebar.jsx ^
                  frontend/src/services/api.js
    Remove-Item backend/app/services/observability_service.py, ^
                backend/app/schemas/observability.py, ^
                backend/app/routes/observability.py, ^
                backend/tests/check_ai_step7.py, ^
                frontend/src/pages/Observability.jsx
The added columns are harmless if left behind, or drop them manually.
