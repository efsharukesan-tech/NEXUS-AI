# Phase 7 – Step 3: Event-Driven Trigger Chains ("When X Happens → Do Y")

Connect Watchdog alerts, Smart File Auto-Organizer folder thresholds, Reminders, Smart
Routines, and Mobile Remote into a reactive, safety-gated automation engine — **zero extra
dependencies**, **strict recursion & cooldown guards**, and **all starter templates disabled
by default**.

NEW files
- backend/app/models/trigger.py               TriggerChain + TriggerExecution SQLite tables
- backend/app/schemas/trigger.py              Pydantic schemas & dry-run test-fire contracts
- backend/app/services/trigger_service.py     non-destructive migration, opt-in seeding, reactive dispatcher, recursion & cooldown guards, read-only folder watcher, asyncio loop
- backend/app/routes/triggers.py              /api/triggers CRUD, executions, test-fire & evaluate-folders
- backend/tests/check_ai_step16.py            mocked offline tests, Scenarios A–F, 20 checks
- frontend/src/components/EventTriggers.jsx   pipeline cards, On/Off toggle, Simulate (Dry-Run), Execution Log

UPDATED files
- backend/app/models/__init__.py              registers TriggerChain and TriggerExecution
- backend/app/main.py                         startup migration + opt-in starter seeding, triggers router, lifespan trigger_loop
- backend/app/services/watchdog_service.py    guarded `watchdog.alert_triggered` emit hook
- backend/app/services/reminder_service.py    guarded `reminder.due` emit hook
- backend/app/services/observability_service.py  adds "trigger" to EXECUTION_SOURCES
- backend/app/routes/observability.py         adds "trigger" to ExecutionSource filter literal
- backend/app/schemas/remote.py               adds pending_organizer_previews + RemoteOrganizerApplyIn
- backend/app/routes/remote.py                exposes previews in /api/remote/status + Bearer-protected POST /api/remote/organizer/runs/{id}/apply (requires confirm=true)
- frontend/src/pages/Schedules.jsx            segmented toggle: Time Schedules | Event Triggers
- frontend/src/pages/Observability.jsx        adds Trigger source badge & dropdown filter
- frontend/src/pages/MobileCompanion.jsx      adds Pending Organizer Preview card with inline confirmation
- frontend/src/services/api.js                adds /api/triggers and mobile remote apply helpers

UNTOUCHED
- backend/app/ai/openai_service.py, agent_service.py, workflow_graph.py, permissions.py
- start_nexus.bat, stop_nexus.bat, desktop/*
- All 352 existing offline tests (check_ai_step2.py–check_ai_step15.py)

## Safety Guarantees
1. **All Starters Disabled:** 3 templates seed idempotently only when `trigger_chains` is empty, all with `enabled=False`.
2. **Recursion Guard:** Nested dispatches with `depth >= 1` are blocked and logged as `skipped_guard`.
3. **Cooldown Deduplication:** Enforces per-chain `cooldown_minutes` (`skipped_cooldown`).
4. **Never Auto-Moves Files:** `create_organizer_preview` is strictly read-only (`status="preview"`). Applying from mobile requires Bearer auth AND explicit `{"confirm": true}` (`400` otherwise).
5. **3-Level Gate Preserved:** `run_routine` executes through the existing LangGraph workflow (`source="trigger"`): Level 1 runs, Level 2 pauses as `awaiting_approval`, Level 3 stays `blocked`.
6. **Dry-Run Default:** `POST /api/triggers/{id}/test-fire` defaults to `dry_run=true`; real execution requires both `dry_run=false` and `confirm=true`.

## Env Flags
- `NEXUS_TRIGGERS_ENABLED` (default `"1"`): `"0"` disables folder watcher loop & event emission hooks.
- `NEXUS_TRIGGERS_TOAST` (default `"1"`): `"0"` suppresses trigger desktop toast notifications.

## Verification
Run from the project root:
```powershell
$env:NEXUS_TRIGGERS_ENABLED='0'; $env:NEXUS_TRIGGERS_TOAST='0'
$env:NEXUS_WATCHDOG_ENABLED='0'; $env:NEXUS_WATCHDOG_TOAST='0'
$env:NEXUS_REMINDERS_ENABLED='0'; $env:NEXUS_REMINDERS_TOAST='0'
foreach ($n in 2..16) { .\backend\venv\Scripts\python.exe "backend/tests/check_ai_step$n.py" }
npm --prefix frontend run build
```
