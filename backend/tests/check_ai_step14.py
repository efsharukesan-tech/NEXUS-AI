"""Offline test for Phase 7 Step 1: Smart Reminders & Daily Briefing.

Zero real Windows popups, zero internet, zero Groq/LLM calls.
Uses an in-memory SQLite DB, injected clocks, and a mock notifier.

Scenarios:
    A  non-destructive schema migration & existing-row preservation
    B  quick-time parsing (+15m, +2h, +1d, tomorrow 09:00, ISO) + validation errors
    C  one-time fire, duplicate-fire guard, daily/weekdays (Fri->Mon) repeat,
       and notifier exception resilience
    D  Complete & Snooze lifecycle
    E  offline build_daily_briefing aggregation (tasks, schedules, reminders, alerts)
    F  /api/reminders/*, /api/briefing, remote Bearer 401 guard, env flags

Run from the backend folder:  python tests/check_ai_step14.py
"""
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ["NEXUS_REMINDERS_ENABLED"] = "0"
os.environ["NEXUS_REMINDERS_TOAST"] = "0"
os.environ["NEXUS_WATCHDOG_ENABLED"] = "0"
os.environ["NEXUS_WATCHDOG_TOAST"] = "0"

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models  # noqa: F401
from app.database import Base, get_db
from app.models.alert import AlertEvent, AlertRule
from app.models.reminder import Reminder
from app.models.remote import RemotePairingCode, RemoteSession
from app.models.routine import Routine
from app.models.scheduled_routine import ScheduledRoutine
from app.models.task import Task
from app.routes import reminders as reminder_routes, remote as remote_routes
from app.services import reminder_service as rs, remote_service as rem_svc, watchdog_service as ws

# ---------- in-memory DB ----------
engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Base.metadata.create_all(engine)
rs.ensure_reminders_schema(engine)
ws.ensure_watchdog_schema(engine)
rem_svc.ensure_schema(engine)
Session = sessionmaker(bind=engine)

passed = 0
failed = 0


def check(name, cond, extra=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
    print(f"{'PASS' if cond else 'FAIL'}  {name}" + (f"   [{extra}]" if (extra and not cond) else ""))


def db_dep():
    db = Session()
    try:
        yield db
    finally:
        db.close()


api_app = FastAPI()
api_app.include_router(reminder_routes.router)
api_app.include_router(reminder_routes.briefing_router)
api_app.include_router(remote_routes.router)
api_app.dependency_overrides[get_db] = db_dep
client = TestClient(api_app)
lan_client = TestClient(api_app, client=("192.168.1.42", 55000))


def reset():
    rem_svc.reset_rate_limiter()
    with Session() as db:
        for model in (Reminder, Task, ScheduledRoutine, Routine, AlertEvent, AlertRule,
                      RemotePairingCode, RemoteSession):
            db.query(model).delete()
        db.commit()


# ==================== SCENARIO A: Migration & Row Preservation ====================
print("\n--- Scenario A: Migration & Row Preservation ---")
reset()
with Session() as db:
    t_keep = Task(title="Existing task", completed=False)
    db.add(t_keep)
    db.commit()
    keep_id = t_keep.id

rs.ensure_reminders_schema(engine)  # idempotent
tables = set(inspect(engine).get_table_names())
cols = {c["name"] for c in inspect(engine).get_columns("reminders")}
with Session() as db:
    kept = db.get(Task, keep_id)
    rem_count = len(db.query(Reminder).all())
check("A1 reminders table exists with required columns",
      "reminders" in tables and
      {"id", "title", "notes", "due_at", "repeat", "status", "notified_desktop",
       "fired_at", "completed_at", "created_at", "updated_at"} <= cols)
check("A2 idempotent migration preserves existing tasks and seeds zero fake reminders",
      kept is not None and kept.title == "Existing task" and rem_count == 0)


# ==================== SCENARIO B: Quick-Time Parser ====================
print("\n--- Scenario B: Quick-Time Parsing & Validation ---")
ref = datetime(2026, 12, 18, 10, 0, tzinfo=timezone.utc)  # Friday 10:00 UTC
check("B1 parses +15m, +2h, +1d offsets",
      rs.parse_due_time("+15m", now=ref) == ref + timedelta(minutes=15) and
      rs.parse_due_time("+2h", now=ref) == ref + timedelta(hours=2) and
      rs.parse_due_time("+1d", now=ref) == ref + timedelta(days=1))

tom = rs.parse_due_time("tomorrow 09:00", now=ref)
check("B2 parses 'tomorrow 09:00' and explicit ISO datetime",
      tom == datetime(2026, 12, 19, 9, 0, tzinfo=timezone.utc) and
      rs.parse_due_time("2026-12-25T14:30:00Z", now=ref) == datetime(2026, 12, 25, 14, 30, tzinfo=timezone.utc))

bad_inputs = ["", "   ", "+0m", "-5m", "someday", "2026-99-99T00:00"]
all_bad_rejected = True
for raw in bad_inputs:
    try:
        rs.parse_due_time(raw, now=ref)
        all_bad_rejected = False
    except rs.ReminderError as exc:
        if exc.status_code != 422:
            all_bad_rejected = False
check("B3 rejects blank, non-positive, and malformed due_at values (422)", all_bad_rejected)


# ==================== SCENARIO C: Firing, Duplicate Guard, Repeat & Resilience ====================
print("\n--- Scenario C: Firing, Repeats & Notifier Resilience ---")
reset()
toasts = []


def mock_notifier(title, msg, severity):
    toasts.append((title, msg, severity))
    return True


fri_now = datetime(2026, 12, 18, 18, 0, tzinfo=timezone.utc)  # Friday
fri_past = fri_now - timedelta(minutes=5)
fri_future = fri_now + timedelta(hours=4)

with Session() as db:
    r_once = Reminder(title="One-time ping", due_at=fri_past, repeat="none", status="pending")
    r_future = Reminder(title="Future ping", due_at=fri_future, repeat="none", status="pending")
    r_daily = Reminder(title="Daily standup", due_at=fri_past, repeat="daily", status="pending")
    r_weekday = Reminder(title="Weekday report", due_at=fri_past, repeat="weekdays", status="pending")
    db.add_all([r_once, r_future, r_daily, r_weekday])
    db.commit()
    id_once, id_fut, id_daily, id_wk = r_once.id, r_future.id, r_daily.id, r_weekday.id

    fired = rs.fire_due_reminders(db, notifier=mock_notifier, now=fri_now)
    row_once = db.get(Reminder, id_once)
    row_fut = db.get(Reminder, id_fut)
    row_daily = db.get(Reminder, id_daily)
    row_wk = db.get(Reminder, id_wk)

    check("C1 fires due reminders, skips future, notifies desktop",
          len(fired) == 3 and len(toasts) == 3 and
          row_once.status == "fired" and row_once.notified_desktop is True and
          row_fut.status == "pending")
    check("C2 daily reminder rolls forward +1 day and stays pending",
          row_daily.status == "pending" and
          rs._as_utc(row_daily.due_at) == fri_past + timedelta(days=1))
    check("C3 weekdays reminder on Friday rolls over to Monday",
          row_wk.status == "pending" and rs._as_utc(row_wk.due_at).weekday() == 0 and
          rs._as_utc(row_wk.due_at).date() == datetime(2026, 12, 21).date(),
          str(row_wk.due_at))

    # Duplicate-fire guard
    toasts.clear()
    fired_again = rs.fire_due_reminders(db, notifier=mock_notifier, now=fri_now)
    check("C4 duplicate-fire guard never re-fires already fired or rolled reminders",
          len(fired_again) == 0 and len(toasts) == 0)

# Notifier exception resilience
def broken_notifier(_t, _m, _s):
    raise RuntimeError("Toast service down")


with Session() as db:
    r_err = Reminder(title="Broken toast test", due_at=fri_past, repeat="none", status="pending")
    db.add(r_err)
    db.commit()
    err_id = r_err.id
    res_err = rs.fire_due_reminders(db, notifier=broken_notifier, now=fri_now)
    row_err = db.get(Reminder, err_id)
check("C5 notifier exception is caught gracefully without crashing",
      len(res_err) == 1 and row_err.status == "fired" and row_err.notified_desktop is False)


# ==================== SCENARIO D: Complete & Snooze Lifecycle ====================
print("\n--- Scenario D: Complete & Snooze ---")
reset()
with Session() as db:
    rem = Reminder(title="Stretch", due_at=fri_past, repeat="none", status="fired")
    db.add(rem)
    db.commit()
    rid = rem.id

r_snz = client.post(f"/api/reminders/{rid}/snooze", json={"minutes": 30})
r_snz_bad = client.post(f"/api/reminders/{rid}/snooze", json={"minutes": 0})
check("D1 snooze pushes due_at forward, sets status=snoozed, validates minutes",
      r_snz.status_code == 200 and r_snz.json()["status"] == "snoozed" and
      r_snz_bad.status_code == 422)

r_done = client.post(f"/api/reminders/{rid}/complete")
check("D2 complete marks status=done and sets completed_at",
      r_done.status_code == 200 and r_done.json()["status"] == "done" and
      r_done.json()["completed_at"] is not None)


# ==================== SCENARIO E: Daily Briefing Aggregation ====================
print("\n--- Scenario E: Offline Daily Briefing ---")
reset()
b_now = datetime(2026, 12, 21, 9, 30, tzinfo=timezone.utc)
with Session() as db:
    db.add_all([
        Task(title="Finish report", completed=False),
        Task(title="Done task", completed=True),
    ])
    rt = Routine(name="Morning Mode", name_key="morning mode", steps_json="[]", is_builtin=False)
    db.add(rt)
    db.commit()
    db.add(ScheduledRoutine(
        routine_id=rt.id, label="Morning Run", schedule_type="daily",
        time_of_day="10:00", enabled=True, next_run_at=b_now + timedelta(minutes=30),
        last_status="pending",
    ))
    db.add_all([
        Reminder(title="Overdue call", due_at=b_now - timedelta(minutes=10), repeat="none", status="pending"),
        Reminder(title="Later today", due_at=b_now + timedelta(hours=2), repeat="none", status="pending"),
        Reminder(title="Next week", due_at=b_now + timedelta(days=5), repeat="none", status="pending"),
    ])
    db.add(AlertEvent(
        metric="cpu_percent", observed_value=95.0, threshold=90.0,
        severity="critical", message="CPU high", notified_desktop=False, acknowledged=False,
    ))
    db.commit()
    brief = rs.build_daily_briefing(db, now=b_now)

check("E1 briefing aggregates pending tasks, next schedule, overdue/today reminders & open alerts",
      brief["pending_tasks_count"] == 1 and
      brief["next_schedule"] is not None and brief["next_schedule"]["label"] == "Morning Run" and
      brief["due_reminders_count"] == 1 and
      len(brief["overdue_reminders"]) == 1 and len(brief["today_reminders"]) == 1 and
      brief["unacknowledged_alerts_count"] == 1 and
      brief["greeting"] in ("Good morning", "Good afternoon", "Good evening"),
      str(brief))


# ==================== SCENARIO F: HTTP Endpoints & Remote Bearer Auth ====================
print("\n--- Scenario F: /api/reminders, /api/briefing & Remote Guard ---")
reset()
r_create = client.post("/api/reminders", json={"title": "Buy milk", "notes": "2L", "due_at": "+15m", "repeat": "none"})
rem_id = r_create.json().get("id")
check("F1 POST /api/reminders creates reminder (201)",
      r_create.status_code == 201 and r_create.json()["title"] == "Buy milk")

r_bad = client.post("/api/reminders", json={"title": "Bad", "due_at": "invalid"})
check("F2 invalid due_at returns 422", r_bad.status_code == 422)

r_patch = client.patch(f"/api/reminders/{rem_id}", json={"title": "Buy oat milk", "repeat": "daily"})
check("F3 PATCH /api/reminders/{id} updates fields",
      r_patch.status_code == 200 and r_patch.json()["title"] == "Buy oat milk" and
      r_patch.json()["repeat"] == "daily")

r_list = client.get("/api/reminders")
r_brief = client.get("/api/briefing")
check("F4 GET /api/reminders and GET /api/briefing return structured responses",
      r_list.status_code == 200 and len(r_list.json()["reminders"]) == 1 and
      r_brief.status_code == 200 and "greeting" in r_brief.json())

# Remote Bearer guard
r_unauth = lan_client.get("/api/remote/status")
code = client.post("/api/remote/pair/start").json()["code"]
tok = lan_client.post("/api/remote/pair/verify", json={"code": code, "device_name": "Phone"}).json()["token"]
r_auth = lan_client.get("/api/remote/status", headers={"Authorization": f"Bearer {tok}"})
check("F5 /api/remote/status enforces 401 without Bearer token and exposes reminder summary when authed",
      r_unauth.status_code == 401 and r_auth.status_code == 200 and
      "due_reminders_count" in r_auth.json() and len(r_auth.json()["upcoming_reminders"]) == 1,
      r_auth.text)

r_del = client.delete(f"/api/reminders/{rem_id}")
r_del2 = client.delete(f"/api/reminders/{rem_id}")
check("F6 DELETE removes reminder (204) and repeat returns 404",
      r_del.status_code == 204 and r_del2.status_code == 404)

check("F7 env flags disable loop and toasts cleanly",
      rs.is_reminders_enabled() is False and rs.is_reminder_toast_enabled() is False)

print(f"\nTOTAL: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
