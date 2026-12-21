"""Offline test for Phase 6 Step 1: Automated Background Routine Scheduler.

No Groq/OpenAI call, no internet, no real app launch, no filesystem change.
Uses real SQLite tables, FastAPI routes, LangGraph workflow, 3-level permission
gate, and a mocked HTTP client for the model.

Scenarios:
    A  non-destructive schema migration & existing-row preservation
    B  next_run_at math for daily, weekdays (Mon-Fri & weekend rollover), interval
    C  due-job execution, duplicate-run guard, disabled skip, Level 2 pause
       (awaiting_approval, never auto-approved), Level 3 blocked, source=scheduler
    D  /api/schedules/* CRUD, validation, run-now, and env toggle

Run from the backend folder:  python tests/check_ai_step10.py
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models  # noqa: F401
from app.ai import agent_service as ag
from app.ai.ai_settings import AISettings
from app.ai.openai_service import OpenAIService
from app.ai.workflow_store import ensure_schema as ensure_workflow_schema
from app.automation import executor as ex
from app.database import Base, get_db
from app.models.agent_workflow import AgentWorkflow, AgentWorkflowStep
from app.models.automation_log import AutomationLog
from app.models.routine import Routine
from app.models.scheduled_routine import ScheduledRoutine
from app.routes import (
    agent_routes,
    observability as obs_routes,
    routines as routine_routes,
    schedules as schedule_routes,
)
from app.services import scheduler_service as ss

# ---------- in-memory DB ----------
engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Base.metadata.create_all(engine)
ensure_workflow_schema(engine)
ss.ensure_scheduler_schema(engine)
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


# ---------- deterministic fake tools ----------
CALLS = []
LEVELS = {"open_app": 1, "close_app": 2, "get_system_status": 1, "restricted_tool": 3}


def open_app(app_name: str):
    CALLS.append(("open_app", app_name))
    return {"success": True, "message": f"Opened {app_name}"}


def close_app(app_name: str):
    CALLS.append(("close_app", app_name))
    return {"success": True, "message": f"Closed {app_name}"}


def get_system_status():
    CALLS.append(("get_system_status", None))
    return {"success": True, "message": "CPU 10%, RAM 35%"}


def restricted_tool(path: str):
    CALLS.append(("restricted_tool", path))
    return {"success": True, "message": "restricted tool ran"}


REGISTRY = {f.__name__: f for f in (open_app, close_app, get_system_status, restricted_tool)}


def fake_permission(action, confirmed=False):
    level = LEVELS.get(action, 1)
    if level == 1:
        return {"level": "LEVEL_1_SAFE", "allowed": True, "requires_confirmation": False, "message": "ok"}
    if level == 2:
        return {"level": "LEVEL_2_CONFIRMATION", "allowed": confirmed,
                "requires_confirmation": not confirmed, "message": "Confirmation required"}
    return {"level": "LEVEL_3_RESTRICTED", "allowed": False,
            "requires_confirmation": False, "message": f"Action '{action}' is restricted"}


ex.check_permission = fake_permission
ex.get_tool = lambda name: REGISTRY[name]


# ---------- fake model transport ----------
class FakeOpenAI:
    def __call__(self, request):
        return httpx.Response(500, json={"error": {"message": "scheduler must not call LLM"}})


SERVICE = [None]

api_app = FastAPI()
api_app.include_router(schedule_routes.router)
api_app.include_router(routine_routes.router)
api_app.include_router(agent_routes.router)
api_app.include_router(obs_routes.router)
api_app.dependency_overrides[get_db] = db_dep
api_app.dependency_overrides[agent_routes.get_agent_service] = lambda: SERVICE[0]
client = TestClient(api_app)


def reset():
    CALLS.clear()
    with Session() as db:
        for model in (ScheduledRoutine, AgentWorkflowStep, AgentWorkflow, Routine, AutomationLog):
            db.query(model).delete()
        db.commit()


def build():
    settings = AISettings(openai_api_key="sk-test", openai_model="test-model", openai_max_retries=0)
    ai = OpenAIService(settings, http_client=httpx.Client(transport=httpx.MockTransport(FakeOpenAI())))
    SERVICE[0] = ag.AgentService(ai, registry=REGISTRY, store=ag.PendingStore())
    return SERVICE[0]


def make_routine(name, steps):
    payload = {"name": name, "steps": [{"action": a, "arguments": args} for a, args in steps]}
    r = client.post("/api/routines", json=payload)
    assert r.status_code == 201, r.text
    return r.json()["id"]


# ==================== SCENARIO A: Schema Migration & Row Preservation ====================
print("\n--- Scenario A: Schema Migration & Row Preservation ---")
reset()
build()
rid_keep = make_routine("Keep Me", [("get_system_status", {})])
ss.ensure_scheduler_schema(engine)  # idempotent re-run
tables = set(inspect(engine).get_table_names())
cols = {c["name"] for c in inspect(engine).get_columns("scheduled_routines")}
with Session() as db:
    kept = db.get(Routine, rid_keep)
check("A1 scheduled_routines table and required columns exist",
      "scheduled_routines" in tables and
      {"id", "routine_id", "label", "schedule_type", "time_of_day", "interval_minutes",
       "enabled", "last_run_at", "next_run_at", "last_status", "last_error",
       "created_at", "updated_at"} <= cols)
check("A2 idempotent migration preserves existing routine rows",
      kept is not None and kept.name == "Keep Me")


# ==================== SCENARIO B: next_run_at Schedule Math ====================
print("\n--- Scenario B: next_run_at Calculation ---")
# 2026-12-16 is Wednesday, 2026-12-18 is Friday, 2026-12-19 is Saturday, 2026-12-20 is Sunday
wed_morning = datetime(2026, 12, 16, 8, 15, tzinfo=timezone.utc)
nxt = ss.compute_next_run("daily", time_of_day="09:00", now=wed_morning)
check("B1 daily before target time schedules same day",
      nxt == datetime(2026, 12, 16, 9, 0, tzinfo=timezone.utc), str(nxt))

nxt = ss.compute_next_run("daily", time_of_day="08:15", now=wed_morning)
check("B2 daily at exact target time schedules next day",
      nxt == datetime(2026, 12, 17, 8, 15, tzinfo=timezone.utc), str(nxt))

fri_evening = datetime(2026, 12, 18, 18, 0, tzinfo=timezone.utc)
nxt = ss.compute_next_run("weekdays", time_of_day="09:30", now=fri_evening)
check("B3 weekdays on Friday after target rolls over to Monday",
      nxt == datetime(2026, 12, 21, 9, 30, tzinfo=timezone.utc) and nxt.weekday() == 0, str(nxt))

sat_morning = datetime(2026, 12, 19, 7, 0, tzinfo=timezone.utc)
nxt = ss.compute_next_run("weekdays", time_of_day="09:30", now=sat_morning)
check("B4 weekdays on Saturday rolls over to Monday",
      nxt == datetime(2026, 12, 21, 9, 30, tzinfo=timezone.utc) and nxt.weekday() == 0, str(nxt))

sun_evening = datetime(2026, 12, 20, 21, 0, tzinfo=timezone.utc)
nxt = ss.compute_next_run("weekdays", time_of_day="09:30", now=sun_evening)
check("B5 weekdays on Sunday rolls over to Monday",
      nxt == datetime(2026, 12, 21, 9, 30, tzinfo=timezone.utc) and nxt.weekday() == 0, str(nxt))

nxt = ss.compute_next_run("weekdays", time_of_day="09:30", now=wed_morning)
check("B6 weekdays on Wednesday before target schedules same day",
      nxt == datetime(2026, 12, 16, 9, 30, tzinfo=timezone.utc), str(nxt))

nxt = ss.compute_next_run("interval", interval_minutes=15, now=wed_morning)
check("B7 interval schedules now + N minutes",
      nxt == wed_morning + timedelta(minutes=15), str(nxt))

bad_interval = False
try:
    ss.compute_next_run("interval", interval_minutes=0, now=wed_morning)
except ss.SchedulerError:
    bad_interval = True
bad_time = False
try:
    ss.compute_next_run("daily", time_of_day="25:99", now=wed_morning)
except ss.SchedulerError:
    bad_time = True
check("B8 invalid interval and HH:MM raise SchedulerError", bad_interval and bad_time)


# ==================== SCENARIO C: Due Execution, Duplicate Guard & Safety ====================
print("\n--- Scenario C: Due Execution, Duplicate Guard & Safety Gate ---")
reset()
agent = build()
r_l1 = make_routine("Health Ping", [("get_system_status", {})])
r_l2 = make_routine("Close Browser", [("close_app", {"app_name": "chrome"})])

t_now = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
t_past = t_now - timedelta(minutes=2)
t_future = t_now + timedelta(hours=3)

with Session() as db:
    s_l1 = ScheduledRoutine(
        routine_id=r_l1, label="Due L1", schedule_type="interval",
        interval_minutes=30, enabled=True, next_run_at=t_past, last_status="pending",
    )
    s_disabled = ScheduledRoutine(
        routine_id=r_l1, label="Disabled Due", schedule_type="interval",
        interval_minutes=30, enabled=False, next_run_at=t_past, last_status="pending",
    )
    s_future = ScheduledRoutine(
        routine_id=r_l1, label="Not Due Yet", schedule_type="interval",
        interval_minutes=30, enabled=True, next_run_at=t_future, last_status="pending",
    )
    s_l2 = ScheduledRoutine(
        routine_id=r_l2, label="Due L2", schedule_type="interval",
        interval_minutes=60, enabled=True, next_run_at=t_past, last_status="pending",
    )
    db.add_all([s_l1, s_disabled, s_future, s_l2])
    db.commit()
    id_l1, id_dis, id_fut, id_l2 = s_l1.id, s_disabled.id, s_future.id, s_l2.id

    fired = ss.run_due_schedules(db, agent, now=t_now)
    row_l1 = db.get(ScheduledRoutine, id_l1)
    row_dis = db.get(ScheduledRoutine, id_dis)
    row_fut = db.get(ScheduledRoutine, id_fut)
    row_l2 = db.get(ScheduledRoutine, id_l2)

    check("C1 due Level 1 routine executes and advances next_run_at",
          len(fired) == 2 and row_l1.last_status == "success" and
          ("get_system_status", None) in CALLS and
          ss._as_utc(row_l1.next_run_at) > t_now, f"fired={len(fired)} status={row_l1.last_status}")
    check("C2 disabled and future schedules are skipped",
          row_dis.last_run_at is None and row_fut.last_run_at is None)
    check("C3 Level 2 scheduled routine pauses as awaiting_approval (never auto-approved)",
          row_l2.last_status == "awaiting_approval" and
          not any(c[0] == "close_app" for c in CALLS), str(row_l2.last_status))

    # Duplicate-run guard
    CALLS.clear()
    fired_again = ss.run_due_schedules(db, agent, now=t_now)
    check("C4 duplicate-run guard prevents same slot from firing twice",
          len(fired_again) == 0 and len(CALLS) == 0)

# Observability records source="scheduler"
obs = client.get("/api/observability/executions?source=scheduler")
check("C5 observability tags scheduled runs with source='scheduler'",
      obs.status_code == 200 and len(obs.json()) == 2 and
      all(e["source"] == "scheduler" for e in obs.json()), obs.text)

# Level 3 tampered routine stays strictly blocked
with Session() as db:
    tampered = Routine(
        name="Tampered L3", name_key="tampered l3",
        steps_json=json.dumps([{"action": "restricted_tool", "arguments": {"path": "C:/Windows"}}]),
        is_builtin=False,
    )
    db.add(tampered)
    db.commit()
    s_l3 = ScheduledRoutine(
        routine_id=tampered.id, label="Blocked L3", schedule_type="interval",
        interval_minutes=15, enabled=True, next_run_at=t_past, last_status="pending",
    )
    db.add(s_l3)
    db.commit()
    l3_id = s_l3.id
    CALLS.clear()
    res_l3 = ss.run_due_schedules(db, agent, now=t_now)
    row_l3 = db.get(ScheduledRoutine, l3_id)
check("C6 Level 3 routine stays strictly blocked and sets error status",
      len(res_l3) == 1 and row_l3.last_status == "error" and not CALLS,
      f"status={row_l3.last_status} err={row_l3.last_error}")


# ==================== SCENARIO D: /api/schedules CRUD, Validation & run-now ====================
print("\n--- Scenario D: /api/schedules API & Validation ---")
reset()
build()
rid = make_routine("API Routine", [("get_system_status", {})])

r_bad_time = client.post("/api/schedules", json={
    "routine_id": rid, "schedule_type": "daily", "time_of_day": "99:00",
})
r_missing_time = client.post("/api/schedules", json={
    "routine_id": rid, "schedule_type": "weekdays",
})
r_bad_int = client.post("/api/schedules", json={
    "routine_id": rid, "schedule_type": "interval", "interval_minutes": 0,
})
r_missing_routine = client.post("/api/schedules", json={
    "routine_id": 999999, "schedule_type": "interval", "interval_minutes": 10,
})
check("D1 invalid schedule payloads and missing routine return 422/404",
      r_bad_time.status_code == 422 and r_missing_time.status_code == 422 and
      r_bad_int.status_code == 422 and r_missing_routine.status_code == 404)

r_create = client.post("/api/schedules", json={
    "routine_id": rid, "label": "Morning Health", "schedule_type": "daily", "time_of_day": "08:30",
})
created = r_create.json()
sid = created.get("id")
check("D2 POST /api/schedules creates schedule with computed next_run_at",
      r_create.status_code == 201 and created["routine_name"] == "API Routine" and
      created["next_run_at"] is not None and created["last_status"] == "pending", r_create.text)

r_list = client.get("/api/schedules")
check("D3 GET /api/schedules lists created schedule with routine metadata",
      r_list.status_code == 200 and len(r_list.json()) == 1 and r_list.json()[0]["id"] == sid)

r_disable = client.patch(f"/api/schedules/{sid}", json={"enabled": False})
check("D4 PATCH disables schedule and clears next_run_at",
      r_disable.status_code == 200 and r_disable.json()["enabled"] is False and
      r_disable.json()["next_run_at"] is None)

r_enable = client.patch(f"/api/schedules/{sid}", json={"enabled": True, "schedule_type": "interval", "interval_minutes": 45})
check("D5 PATCH re-enables and updates cadence with recomputed next_run_at",
      r_enable.status_code == 200 and r_enable.json()["enabled"] is True and
      r_enable.json()["schedule_type"] == "interval" and r_enable.json()["interval_minutes"] == 45 and
      r_enable.json()["next_run_at"] is not None)

CALLS.clear()
r_now = client.post(f"/api/schedules/{sid}/run-now")
check("D6 POST /api/schedules/{id}/run-now executes immediately with source='scheduler'",
      r_now.status_code == 200 and r_now.json()["schedule"]["last_status"] == "success" and
      ("get_system_status", None) in CALLS and
      client.get("/api/observability/executions?source=scheduler").json()[0]["source"] == "scheduler",
      r_now.text)

r_del = client.delete(f"/api/schedules/{sid}")
r_del2 = client.delete(f"/api/schedules/{sid}")
check("D7 DELETE removes schedule cleanly (204) and repeat returns 404",
      r_del.status_code == 204 and r_del2.status_code == 404)

# Environment toggle check
prev_env = os.environ.get("NEXUS_SCHEDULER_ENABLED")
os.environ["NEXUS_SCHEDULER_ENABLED"] = "0"
disabled_flag = ss.is_scheduler_enabled()
os.environ["NEXUS_SCHEDULER_ENABLED"] = "1"
enabled_flag = ss.is_scheduler_enabled()
if prev_env is None:
    os.environ.pop("NEXUS_SCHEDULER_ENABLED", None)
else:
    os.environ["NEXUS_SCHEDULER_ENABLED"] = prev_env
check("D8 NEXUS_SCHEDULER_ENABLED toggles background loop cleanly",
      disabled_flag is False and enabled_flag is True)

print(f"\nTOTAL: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
