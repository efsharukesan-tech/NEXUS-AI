# Phase 6 – Step 2: Proactive System Alerts & Watchdog

Continuously monitor CPU, memory, disk, and battery health with configurable threshold rules,
per-rule cooldown deduplication, non-blocking Windows toast notifications, acknowledgment
tracking, and live warning banners in **Observability** and the **/mobile** companion.
Zero heavy dependencies — reuses `remote_service.get_remote_system_status` and runs inside
FastAPI's `lifespan` alongside the Phase 6 Step 1 scheduler.

NEW files
- backend/app/models/alert.py                 AlertRule (`alert_rules`) + AlertEvent (`alert_events`) SQLite tables
- backend/app/schemas/alert.py                Pydantic schemas & validation (threshold 1–100, cooldown >= 1)
- backend/app/services/watchdog_service.py    non-destructive migration, idempotent rule seeding, evaluation, cooldown dedup, toast notifier, asyncio loop
- backend/app/routes/alerts.py                /api/alerts endpoints (rules, events, acknowledge, acknowledge-all, check-now)
- backend/tests/check_ai_step11.py            offline test suite, Scenarios A–D, 19 checks
- frontend/src/pages/Alerts.jsx               Alerts tab (health snapshot, Check Now, events + ack, editable rules table)

UPDATED files
- backend/app/models/__init__.py              registers AlertRule and AlertEvent
- backend/app/main.py                         startup migration + default rule seeding, alerts router & lifespan watchdog loop
- backend/app/schemas/remote.py               adds unacknowledged_alerts_count & active_alerts to RemoteStatusOut
- backend/app/routes/remote.py                populates active alert summary on Bearer-authenticated GET /api/remote/status
- frontend/src/components/Sidebar.jsx         adds "Alerts" nav item with live open-alert badge
- frontend/src/App.jsx                        polls open alert count, passes badge to Sidebar, mounts <Alerts />
- frontend/src/pages/Observability.jsx        compact warning banner shown only when unacknowledged alerts > 0
- frontend/src/pages/MobileCompanion.jsx      compact warning banner shown only when unacknowledged alerts > 0
- frontend/src/services/api.js                adds /api/alerts API helpers

UNTOUCHED
- backend/app/ai/openai_service.py            strictly unchanged
- backend/app/ai/agent_service.py             strictly unchanged
- backend/app/ai/workflow_graph.py            strictly unchanged
- backend/app/automation/permissions.py       strictly unchanged

## Configuration
- `NEXUS_WATCHDOG_ENABLED` (default `"1"`): set to `"0"` to disable the 60-second background watchdog loop.
- `NEXUS_WATCHDOG_TOAST` (default `"1"`): set to `"0"` to suppress Windows PowerShell toast popups (offline tests set both to `"0"`).

## Default Seeded Rules (Idempotent — Only When Table Is Empty)
- **CPU Usage:** `>= 90%`, `critical`, cooldown `15 min`
- **Memory Usage:** `>= 90%`, `warning`, cooldown `15 min`
- **Disk Usage:** `>= 90%`, `warning`, cooldown `60 min`
- **Battery Level:** `<= 20%`, `warning`, cooldown `15 min` (only triggers when discharging / not plugged in; skipped if absent)

## API Summary (`/api/alerts`)
- `GET /api/alerts/rules` – list all threshold rules
- `PATCH /api/alerts/rules/{rule_id}` – update `threshold` (1–100), `cooldown_minutes` (>= 1), `severity`, `desktop_notify`, or `enabled`
- `GET /api/alerts/events?unacknowledged_only=&limit=50` – recent events + `unacknowledged_count`
- `POST /api/alerts/events/{event_id}/acknowledge` – acknowledge a single alert
- `POST /api/alerts/events/acknowledge-all` – acknowledge all open alerts
- `POST /api/alerts/check-now` – run one immediate evaluation tick and return snapshot + newly created alerts

Mobile Remote integration:
- `GET /api/remote/status` *(Bearer required)* now includes `unacknowledged_alerts_count` and up to 5 recent `active_alerts`.

## Verification
Run from the project root:
```powershell
foreach ($n in 2..11) { .\backend\venv\Scripts\python.exe "backend/tests/check_ai_step$n.py" }
npm --prefix frontend run build
```
