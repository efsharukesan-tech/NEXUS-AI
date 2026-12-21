# Phase 6 – Step 1: Automated Background Routine Scheduler

Schedule any Smart Routine to run automatically on a **Daily**, **Weekdays (Mon–Fri)**,
or **Every N minutes** cadence — zero extra dependencies, pure-Python `asyncio`, and full
3-level safety enforcement. The background polling loop starts and stops cleanly inside
FastAPI's `lifespan` and records every run in Observability with `source="scheduler"`.

NEW files
- backend/app/models/scheduled_routine.py     ScheduledRoutine SQLite table (`scheduled_routines`)
- backend/app/schemas/schedule.py             Pydantic schemas & strict HH:MM / interval validation
- backend/app/services/scheduler_service.py   non-destructive migration, next_run_at math, duplicate-run guard, asyncio polling loop
- backend/app/routes/schedules.py             /api/schedules CRUD + run-now endpoints
- backend/tests/check_ai_step10.py            offline test suite, Scenarios A–D, 24 checks
- frontend/src/pages/Schedules.jsx            Schedules tab (create form, list, status badges, toggle, Run Now, Delete)

UPDATED files
- backend/app/models/__init__.py              registers ScheduledRoutine
- backend/app/main.py                         startup schema migration, schedules router & FastAPI lifespan loop
- backend/app/services/observability_service.py  adds "scheduler" to EXECUTION_SOURCES
- backend/app/routes/observability.py         adds "scheduler" to ExecutionSource filter literal
- frontend/src/pages/Observability.jsx        adds "scheduler" (and "remote") source badge & dropdown filters
- frontend/src/App.jsx                        mounts <Schedules /> tab
- frontend/src/components/Sidebar.jsx         adds "Schedules" navigation item
- frontend/src/services/api.js                adds /api/schedules API helpers

UNTOUCHED
- backend/app/ai/openai_service.py            strictly unchanged
- backend/app/ai/agent_service.py             reused via `start_routine` (no second executor)
- backend/app/ai/workflow_graph.py            3-level safety gate behaves identically for unattended runs
- backend/app/automation/permissions.py       strictly unchanged

## Configuration
- `NEXUS_SCHEDULER_ENABLED` (env flag, default `"1"`): set to `"0"` to disable the background polling loop (e.g., for offline tests or maintenance).
- Default poll interval: **30 seconds** (`POLL_INTERVAL_SECONDS = 30`).

## Safety Guarantees
1. **No Unattended Approvals:** Level 1 routines complete automatically (`last_status="success"`). Level 2 steps **pause** with `last_status="awaiting_approval"` and are never auto-approved in the background. Level 3 remains strictly blocked (`last_status="error"`).
2. **Duplicate-Run Guard:** `next_run_at` is advanced and committed **before** invoking `agent.start_routine`, preventing the same slot from firing twice even across slow runs or overlapping ticks.
3. **Observability Lineage:** Every scheduled run tags its `AgentWorkflow` row with `source="scheduler"` so it appears and filters cleanly in the Observability tab.
4. **Non-Destructive Migration:** `ensure_scheduler_schema(engine)` uses `checkfirst=True` and never drops or rewrites existing tables or rows.

## API Summary (`/api/schedules`)
- `GET /api/schedules` – list all schedules with routine name, cadence, `next_run_at`, `last_run_at`, and `last_status`
- `POST /api/schedules` – create a schedule (`201`; validates `HH:MM`, `interval_minutes >= 1`, and routine existence)
- `PATCH /api/schedules/{schedule_id}` – update timing or toggle `enabled` (recomputes `next_run_at` when changed or re-enabled)
- `POST /api/schedules/{schedule_id}/run-now` – trigger immediately through the same runner & safety gate
- `DELETE /api/schedules/{schedule_id}` – delete a schedule (`204`)

## Verification
Run from the project root:
```powershell
foreach ($n in 2..10) { .\backend\venv\Scripts\python.exe "backend/tests/check_ai_step$n.py" }
npm --prefix frontend run build
```
