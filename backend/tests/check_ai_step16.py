"""Offline test for Phase 7 Step 3: Event-Driven Trigger Chains.

Zero real popups, zero real user folders touched, zero Groq/LLM calls.
Uses in-memory SQLite, TemporaryDirectory, injected clock/notifier/process provider.

Scenarios:
    A  non-destructive migration, row preservation, idempotent seeding (all enabled=False)
    B  watchdog.alert_triggered matching/non-matching, create_reminder, capture_process_snapshot
    C  organizer.folder_threshold read-only scan, skip rules, protected-path rejection, preview only
    D  run_routine L1/L2/L3 safety enforcement + observability source='trigger'
    E  cooldown dedup, recursion guard (depth>=1), exception resilience
    F  /api/triggers CRUD, test-fire dry-run/confirm enforcement, remote previews & 401/400 guards

Run from the backend folder:  python tests/check_ai_step16.py
"""
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ["NEXUS_TRIGGERS_ENABLED"] = "0"
os.environ["NEXUS_TRIGGERS_TOAST"] = "0"
os.environ["NEXUS_WATCHDOG_ENABLED"] = "0"
os.environ["NEXUS_WATCHDOG_TOAST"] = "0"
os.environ["NEXUS_REMINDERS_ENABLED"] = "0"
os.environ["NEXUS_REMINDERS_TOAST"] = "0"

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
from app.models.organizer import OrganizerMove, OrganizerRule, OrganizerRun
from app.models.reminder import Reminder
from app.models.remote import RemotePairingCode, RemoteSession
from app.models.routine import Routine
from app.models.task import Task
from app.models.trigger import TriggerChain, TriggerExecution
from app.routes import (
    agent_routes,
    observability as obs_routes,
    remote as remote_routes,
    routines as routine_routes,
    triggers as trigger_routes,
)
from app.services import (
    organizer_service,
    reminder_service,
    remote_service,
    trigger_service as ts,
)

# ---------- in-memory DB ----------
engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Base.metadata.create_all(engine)
ensure_workflow_schema(engine)
organizer_service.ensure_organizer_schema(engine)
reminder_service.ensure_reminders_schema(engine)
remote_service.ensure_schema(engine)
ts.ensure_triggers_schema(engine)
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


# ---------- fake tools & AI ----------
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
    return {"success": True, "message": "CPU 10%, RAM 40%"}


def restricted_tool(path: str):
    CALLS.append(("restricted_tool", path))
    return {"success": True, "message": "restricted ran"}


REGISTRY = {f.__name__: f for f in (open_app, close_app, get_system_status, restricted_tool)}


def fake_permission(action, confirmed=False):
    lvl = LEVELS.get(action, 1)
    if lvl == 1:
        return {"level": "LEVEL_1_SAFE", "allowed": True, "requires_confirmation": False, "message": "ok"}
    if lvl == 2:
        return {"level": "LEVEL_2_CONFIRMATION", "allowed": confirmed,
                "requires_confirmation": not confirmed, "message": "Approval needed"}
    return {"level": "LEVEL_3_RESTRICTED", "allowed": False,
            "requires_confirmation": False, "message": f"Action '{action}' is restricted"}


ex.check_permission = fake_permission
ex.get_tool = lambda name: REGISTRY[name]


class FakeOpenAI:
    def __call__(self, request):
        return httpx.Response(500, json={"error": {"message": "triggers must not call LLM"}})


SERVICE = [None]

api_app = FastAPI()
api_app.include_router(trigger_routes.router)
api_app.include_router(routine_routes.router)
api_app.include_router(agent_routes.router)
api_app.include_router(obs_routes.router)
api_app.include_router(remote_routes.router)
api_app.dependency_overrides[get_db] = db_dep
api_app.dependency_overrides[agent_routes.get_agent_service] = lambda: SERVICE[0]
client = TestClient(api_app)
lan_client = TestClient(api_app, client=("192.168.1.42", 55000))


def build():
    settings = AISettings(openai_api_key="sk-test", openai_model="test-model", openai_max_retries=0)
    ai = OpenAIService(settings, http_client=httpx.Client(transport=httpx.MockTransport(FakeOpenAI())))
    SERVICE[0] = ag.AgentService(ai, registry=REGISTRY, store=ag.PendingStore())
    return SERVICE[0]


def reset(seed=False):
    CALLS.clear()
    remote_service.reset_rate_limiter()
    with Session() as db:
        for model in (TriggerExecution, TriggerChain, OrganizerMove, OrganizerRun, OrganizerRule,
                      Reminder, AgentWorkflowStep, AgentWorkflow, Routine, AutomationLog,
                      Task, RemotePairingCode, RemoteSession):
            db.query(model).delete()
        db.commit()
        if seed:
            ts.seed_default_triggers(db)


def make_routine(name, steps):
    r = client.post("/api/routines", json={
        "name": name, "steps": [{"action": a, "arguments": args} for a, args in steps],
    })
    assert r.status_code == 201, r.text
    return r.json()["id"]


t0 = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)


# ==================== SCENARIO A: Migration & Idempotent Starter Seeding ====================
print("\n--- Scenario A: Migration & Starter Seeding ---")
reset(seed=False)
build()
with Session() as db:
    t_keep = Task(title="Preserve me", completed=False)
    db.add(t_keep)
    db.commit()
    keep_id = t_keep.id

ts.ensure_triggers_schema(engine)
tables = set(inspect(engine).get_table_names())
with Session() as db:
    first = ts.seed_default_triggers(db)
    second = ts.seed_default_triggers(db)
    chains = db.scalars(select(TriggerChain)).all()
    kept = db.get(Task, keep_id)

check("A1 trigger_chains and trigger_executions tables exist",
      {"trigger_chains", "trigger_executions"} <= tables)
check("A2 seeds 3 starter templates all with enabled=False",
      first == 3 and len(chains) == 3 and all(c.enabled is False for c in chains))
check("A3 seeding is strictly idempotent and preserves existing rows",
      second == 0 and kept is not None and kept.title == "Preserve me")


# ==================== SCENARIO B: Watchdog Matching, Reminder & Process Snapshot ====================
print("\n--- Scenario B: Watchdog Actions ---")
reset(seed=True)
with Session() as db:
    for c in db.scalars(select(TriggerChain)).all():
        if c.event_type == "watchdog.alert_triggered":
            c.enabled = True
    db.commit()

    # Non-matching metric -> zero executions
    evs_none = ts.dispatch_trigger_event(
        db, "watchdog.alert_triggered",
        {"metric": "disk_percent", "observed_value": 95.0, "severity": "warning"},
        now=t0,
    )
    check("B1 non-matching watchdog metric creates zero executions", len(evs_none) == 0)

    # Low battery -> create_reminder
    evs_bat = ts.dispatch_trigger_event(
        db, "watchdog.alert_triggered",
        {"metric": "battery_percent", "observed_value": 15.0, "severity": "warning"},
        now=t0,
    )
    rems = db.scalars(select(Reminder)).all()
    check("B2 low battery alert creates reminder cleanly",
          len(evs_bat) == 1 and evs_bat[0].status == "executed" and len(rems) == 1 and
          "charger" in rems[0].title.lower(), str(evs_bat[0].result_json if evs_bat else "empty"))

    # High memory -> capture_process_snapshot with injected provider
    sample_procs = [{"pid": 123, "name": "python.exe", "cpu_percent": 12.0, "memory_percent": 40.5}]
    evs_mem = ts.dispatch_trigger_event(
        db, "watchdog.alert_triggered",
        {"metric": "memory_percent", "observed_value": 93.0, "severity": "warning"},
        now=t0,
        process_provider=lambda _n: sample_procs,
    )
    snap = json.loads(evs_mem[0].result_json) if evs_mem else {}
    check("B3 high memory alert captures structured process snapshot",
          len(evs_mem) == 1 and evs_mem[0].status == "executed" and
          snap.get("processes") == sample_procs)


# ==================== SCENARIO C: Folder Threshold Read-Only Preview ====================
print("\n--- Scenario C: Read-Only Folder Threshold Watcher ---")
reset()
with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp) / "Downloads"
    folder.mkdir()
    (folder / "a.pdf").write_text("pdf1", encoding="utf-8")
    (folder / "b.txt").write_text("txt1", encoding="utf-8")
    (folder / "c.png").write_text("png1", encoding="utf-8")
    # Files that must be skipped
    (folder / "downloading.crdownload").write_text("partial", encoding="utf-8")
    (folder / "chunk.part").write_text("partial", encoding="utf-8")
    (folder / "temp.tmp").write_text("temp", encoding="utf-8")
    sub = folder / "Subdir"
    sub.mkdir()
    (sub / "nested.txt").write_text("nested", encoding="utf-8")

    # Protected path rejected on creation
    r_prot = client.post("/api/triggers", json={
        "name": "Bad System Watch",
        "event_type": "organizer.folder_threshold",
        "condition": {"source_dir": r"C:\Windows\System32", "min_files": 1},
        "action_type": "create_organizer_preview",
        "action_config": {"source_dir": r"C:\Windows\System32"},
    })
    check("C1 protected system path is rejected (422)", r_prot.status_code == 422)

    # Threshold 4: only 3 countable files exist -> should NOT trigger
    _, cnt = ts.count_top_level_files(str(folder))
    check("C2 count_top_level_files skips .crdownload/.part/.tmp and subfolders",
          cnt == 3, f"got {cnt}")

    with Session() as db:
        ch = TriggerChain(
            name="Folder Preview",
            event_type="organizer.folder_threshold",
            condition_json=json.dumps({"source_dir": str(folder), "min_files": 3}),
            action_type="create_organizer_preview",
            action_config_json=json.dumps({"source_dir": str(folder)}),
            cooldown_minutes=60,
            enabled=True,
        )
        db.add(ch)
        db.commit()
        res_folder = ts.evaluate_folder_thresholds(db, now=t0)
        runs = db.scalars(select(OrganizerRun)).all()

    check("C3 folder threshold creates read-only preview run and moves ZERO files",
          len(res_folder["triggered_executions"]) == 1 and
          len(runs) == 1 and runs[0].status == "preview" and runs[0].planned_count == 3 and
          (folder / "a.pdf").exists() and (folder / "b.txt").exists() and (folder / "c.png").exists())


# ==================== SCENARIO D: Routine Safety Gate & source='trigger' ====================
print("\n--- Scenario D: Routine Safety Gate & Observability ---")
reset()
agent = build()
r_l1 = make_routine("Safe Check", [("get_system_status", {})])
r_l2 = make_routine("Needs Approval", [("close_app", {"app_name": "chrome"})])

with Session() as db:
    tampered = Routine(
        name="Tampered L3", name_key="tampered l3",
        steps_json=json.dumps([{"action": "restricted_tool", "arguments": {"path": "C:/Windows"}}]),
        is_builtin=False,
    )
    db.add(tampered)
    db.commit()
    r_l3_id = tampered.id

    c1 = TriggerChain(name="L1 Chain", event_type="reminder.due", condition_json="{}",
                      action_type="run_routine", action_config_json=json.dumps({"routine_id": r_l1}),
                      cooldown_minutes=15, enabled=True)
    c2 = TriggerChain(name="L2 Chain", event_type="reminder.due", condition_json="{}",
                      action_type="run_routine", action_config_json=json.dumps({"routine_id": r_l2}),
                      cooldown_minutes=15, enabled=True)
    c3 = TriggerChain(name="L3 Chain", event_type="reminder.due", condition_json="{}",
                      action_type="run_routine", action_config_json=json.dumps({"routine_id": r_l3_id}),
                      cooldown_minutes=15, enabled=True)
    db.add_all([c1, c2, c3])
    db.commit()

    evs = ts.dispatch_trigger_event(
        db, "reminder.due", {"title": "Ping", "repeat": "none"}, now=t0, agent=agent,
    )
    statuses = {ev.chain.name: ev.status for ev in evs}

obs_trig = client.get("/api/observability/executions?source=trigger")
check("D1 L1 executes, L2 pauses awaiting_approval, L3 blocked with zero L2/L3 calls",
      statuses == {"L1 Chain": "executed", "L2 Chain": "awaiting_approval", "L3 Chain": "blocked"} and
      ("get_system_status", None) in CALLS and
      not any(c[0] in ("close_app", "restricted_tool") for c in CALLS),
      str(statuses))
check("D2 observability records and filters source='trigger'",
      obs_trig.status_code == 200 and len(obs_trig.json()) == 2 and
      all(e["source"] == "trigger" for e in obs_trig.json()), obs_trig.text)


# ==================== SCENARIO E: Cooldown, Recursion Guard & Resilience ====================
print("\n--- Scenario E: Cooldown, Recursion Guard & Resilience ---")
reset()
with Session() as db:
    ch_cd = TriggerChain(
        name="Notify Chain", event_type="watchdog.alert_triggered",
        condition_json=json.dumps({"metric": "cpu_percent"}),
        action_type="notify_desktop", action_config_json=json.dumps({"title": "CPU Alert"}),
        cooldown_minutes=30, enabled=True,
    )
    db.add(ch_cd)
    db.commit()

    # Recursion guard (depth >= 1)
    ev_guard = ts.dispatch_trigger_event(
        db, "watchdog.alert_triggered", {"metric": "cpu_percent"}, depth=1, now=t0,
        notifier=lambda *_: True,
    )
    check("E1 recursion guard blocks nested dispatch (skipped_guard)",
          len(ev_guard) == 1 and ev_guard[0].status == "skipped_guard")

    # First real run succeeds
    ev1 = ts.dispatch_trigger_event(
        db, "watchdog.alert_triggered", {"metric": "cpu_percent"}, depth=0, now=t0,
        notifier=lambda *_: True,
    )
    # Second run inside cooldown is skipped
    ev2 = ts.dispatch_trigger_event(
        db, "watchdog.alert_triggered", {"metric": "cpu_percent"}, depth=0,
        now=t0 + timedelta(minutes=10), notifier=lambda *_: True,
    )
    check("E2 cooldown deduplication skips repeated triggers within cooldown_minutes",
          ev1[0].status == "executed" and ev2[0].status == "skipped_cooldown")

    # Notifier crash logged as status=error without raising
    ev_err = ts.dispatch_trigger_event(
        db, "watchdog.alert_triggered", {"metric": "cpu_percent"}, depth=0,
        now=t0 + timedelta(minutes=45),
        notifier=lambda *_: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    check("E3 failing chain logs status='error' without crashing caller",
          len(ev_err) == 1 and ev_err[0].status == "error" and "boom" in (ev_err[0].error_message or ""))


# ==================== SCENARIO F: API test-fire & Remote Organizer Apply ====================
print("\n--- Scenario F: API test-fire & Remote Apply Guards ---")
reset()
r_ch = client.post("/api/triggers", json={
    "name": "API Reminder Chain",
    "event_type": "watchdog.alert_triggered",
    "condition": {"metric": "memory_percent"},
    "action_type": "create_reminder",
    "action_config": {"title": "Check RAM", "due_at": "+10m"},
    "cooldown_minutes": 10,
    "enabled": False,
})
cid = r_ch.json().get("id")
check("F1 POST /api/triggers creates chain (201)", r_ch.status_code == 201 and cid is not None)

# Default dry-run creates zero reminders
r_dry = client.post(f"/api/triggers/{cid}/test-fire", json={
    "payload": {"metric": "memory_percent", "observed_value": 94},
})
with Session() as db:
    rem_after_dry = len(db.scalars(select(Reminder)).all())
check("F2 test-fire defaults to dry_run=true with zero side effects",
      r_dry.status_code == 200 and r_dry.json()["dry_run"] is True and
      r_dry.json()["matched"] is True and rem_after_dry == 0)

# Real test-fire without confirm=true rejected (400)
r_noconf = client.post(f"/api/triggers/{cid}/test-fire", json={
    "payload": {"metric": "memory_percent"}, "dry_run": False, "confirm": False,
})
check("F3 real test-fire requires confirm=true (400 otherwise)", r_noconf.status_code == 400)

# Real test-fire with dry_run=false and confirm=true executes
r_real = client.post(f"/api/triggers/{cid}/test-fire", json={
    "payload": {"metric": "memory_percent"}, "dry_run": False, "confirm": True,
})
check("F4 confirmed test-fire executes action and records execution log",
      r_real.status_code == 200 and r_real.json()["execution"]["status"] == "executed")

# Remote Organizer preview & apply guards
with tempfile.TemporaryDirectory() as tmp:
    src = Path(tmp) / "InboxFiles"
    src.mkdir()
    (src / "note.txt").write_text("hello", encoding="utf-8")
    with Session() as db:
        prev_run = organizer_service.create_preview_run(db, source_dir=str(src))
        run_id = prev_run.id

    r_unauth_apply = lan_client.post(f"/api/remote/organizer/runs/{run_id}/apply", json={"confirm": True})
    code = client.post("/api/remote/pair/start").json()["code"]
    tok = lan_client.post("/api/remote/pair/verify", json={"code": code, "device_name": "Phone"}).json()["token"]
    hdr = {"Authorization": f"Bearer {tok}"}

    r_status = lan_client.get("/api/remote/status", headers=hdr)
    r_bad_apply = lan_client.post(f"/api/remote/organizer/runs/{run_id}/apply", headers=hdr, json={"confirm": False})
    r_ok_apply = lan_client.post(f"/api/remote/organizer/runs/{run_id}/apply", headers=hdr, json={"confirm": True})

    check("F5 /api/remote/status exposes pending_organizer_previews and apply enforces 401 & confirm=true (400)",
          r_unauth_apply.status_code == 401 and
          r_status.status_code == 200 and
          len(r_status.json()["pending_organizer_previews"]) == 1 and
          r_bad_apply.status_code == 400 and
          r_ok_apply.status_code == 200 and r_ok_apply.json()["moved_count"] == 1 and
          (src / "Documents" / "note.txt").exists(), r_ok_apply.text)

r_del = client.delete(f"/api/triggers/{cid}")
check("F6 DELETE /api/triggers/{id} cleans up chain (204) and env flags work",
      r_del.status_code == 204 and ts.is_triggers_enabled() is False and ts.is_triggers_toast_enabled() is False)

print(f"\nTOTAL: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
