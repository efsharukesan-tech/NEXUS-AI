# Phase 7 – Step 1: Smart Reminders & Daily Briefing

Turn existing tasks, scheduled routines, and watchdog alerts into a cohesive daily assistant
loop — **zero extra dependencies**, **zero LLM calls** for briefings, and full reuse of the
existing Windows toast helper from `watchdog_service.py`.

NEW files
- backend/app/models/reminder.py              Reminder SQLite table (`reminders`)
- backend/app/schemas/reminder.py             Pydantic schemas & snooze/repeat validation
- backend/app/services/reminder_service.py    non-destructive migration, quick-time parser, repeat rollover, toast runner, offline Daily Briefing, asyncio loop
- backend/app/routes/reminders.py             /api/reminders CRUD + complete/snooze + /api/briefing
- backend/tests/check_ai_step14.py            mocked offline tests, Scenarios A–F, 20 checks
- frontend/src/pages/Reminders.jsx            Reminders tab (quick-add presets, custom datetime, filter chips, Done/Snooze/Delete)

UPDATED files
- backend/app/models/__init__.py              registers Reminder
- backend/app/main.py                         startup migration, reminders & briefing routers, lifespan reminder_loop
- backend/app/schemas/remote.py               adds due_reminders_count & upcoming_reminders to RemoteStatusOut
- backend/app/routes/remote.py                populates reminder summary on Bearer-protected GET /api/remote/status
- frontend/src/components/Sidebar.jsx         adds "Reminders" nav item with live due-count badge
- frontend/src/App.jsx                        polls due_reminders_count, mounts <Reminders />
- frontend/src/pages/Overview.jsx             adds compact Daily Briefing card with quick Done / Snooze buttons
- frontend/src/pages/MobileCompanion.jsx      adds compact Today's Briefing strip
- frontend/src/services/api.js                adds /api/reminders and /api/briefing helpers

UNTOUCHED
- backend/app/ai/openai_service.py, agent_service.py, workflow_graph.py, permissions.py
- start_nexus.bat, stop_nexus.bat, desktop/*
- All 300 existing offline tests (check_ai_step2.py–check_ai_step13.py)

## Configuration
- `NEXUS_REMINDERS_ENABLED` (default `"1"`): set to `"0"` to disable the 30-second background loop.
- `NEXUS_REMINDERS_TOAST` (default `"1"`): set to `"0"` to suppress reminder desktop toast notifications.

## Quick-Time Formats
`POST /api/reminders` and `PATCH /api/reminders/{id}` accept:
- Relative offsets: `+15m`, `+2h`, `+1d`
- Shorthand: `today HH:MM`, `tomorrow HH:MM` (defaults to `09:00` if time omitted)
- Explicit ISO datetime: `2026-12-22T09:30` or `2026-12-22T09:30:00Z`

## API Summary
- `GET /api/reminders?status=&include_done=false` – list reminders + `due_count`
- `POST /api/reminders` – create reminder (`201`)
- `PATCH /api/reminders/{id}` – update title, notes, due time, or repeat rule
- `POST /api/reminders/{id}/complete` – mark `done` (`completed_at` recorded)
- `POST /api/reminders/{id}/snooze` – push `due_at` forward (`minutes` `1–1440`, default `15`)
- `DELETE /api/reminders/{id}` – delete cleanly (`204`)
- `GET /api/briefing` – instant zero-LLM Daily Briefing (pending tasks, next/today routines, overdue/today reminders, open watchdog alerts)

## Verification
Run from the project root:
```powershell
$env:NEXUS_REMINDERS_ENABLED='0'; $env:NEXUS_REMINDERS_TOAST='0'; $env:NEXUS_WATCHDOG_ENABLED='0'; $env:NEXUS_WATCHDOG_TOAST='0'
foreach ($n in 2..14) { .\backend\venv\Scripts\python.exe "backend/tests/check_ai_step$n.py" }
npm --prefix frontend run build
```
