"""Offline test for Phase 5 Step 1: Observability, Evaluation & Replay.

No Groq/OpenAI call, no internet, no real app launch, no filesystem change.
Real SQLAlchemy tables/routes/LangGraph workflow are used; tools are
deterministic in-memory mocks and the clock is fake and monotonic.

Scenarios:
    A  non-destructive migration + telemetry for chat/routine/failed/pause/cancel/block
    B  summary calculations, tool reliability, execution filters and trace detail
    C  Safe Replay: lineage, no model call, Level 1/2/3 enforcement, existing approvals

Run from the backend folder:  python tests/check_ai_step7.py
"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models  # noqa: F401  (registers every table)
from app.ai import agent_service as ag
from app.ai.ai_settings import AISettings
from app.ai.openai_service import OpenAIService
from app.ai.workflow_store import ensure_schema as ensure_workflow_schema
from app.automation import executor as ex
from app.database import Base, get_db
from app.models.agent_workflow import AgentWorkflow, AgentWorkflowStep
from app.models.automation_log import AutomationLog
from app.models.routine import Routine
from app.models.task import Task
from app.routes import agent_routes
from app.routes import observability as obs_routes
from app.routes import routines as routine_routes

# ---------- in-memory DB (same schemas as production) ----------
engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Base.metadata.create_all(engine)
ensure_workflow_schema(engine)
Session = sessionmaker(bind=engine)

failed = 0


def check(name, cond, extra=""):
    global failed
    failed += not cond
    print(f"{'PASS' if cond else 'FAIL'}  {name}" + (f"   [{extra}]" if (extra and not cond) else ""))


def db_dep():
    db = Session()
    try:
        yield db
    finally:
        db.close()


# ---------- deterministic fake tools (never touch the real laptop) ----------
CALLS = []
FAIL_STATUS = [False]
LEVELS = {"open_app": 1, "close_app": 2, "get_system_status": 1, "restricted_tool": 3}
DEFAULT_LEVELS = dict(LEVELS)


def open_app(app_name: str):
    CALLS.append(("open_app", app_name))
    return {"success": True, "message": f"Opened {app_name}"}


def close_app(app_name: str):
    CALLS.append(("close_app", app_name))
    return {"success": True, "message": f"Closed {app_name}"}


def get_system_status():
    CALLS.append(("get_system_status", None))
    if FAIL_STATUS[0]:
        return {"success": False, "message": "Sensor error"}
    return {"success": True, "message": "CPU 12%, RAM 41%"}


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

# ---------- fake monotonic clock for deterministic latency ----------
clock_now = [0.0]


def tick_clock():
    clock_now[0] += 0.05  # every clock read advances 50 ms
    return clock_now[0]


# ---------- fake model transport ----------
def completion(message, finish):
    return {"id": "c", "object": "chat.completion", "created": 1, "model": "m",
            "choices": [{"index": 0, "finish_reason": finish, "message": message}]}


def text_reply(content):
    return httpx.Response(200, json=completion({"role": "assistant", "content": content}, "stop"))


def tool_reply(*calls):
    tcs = [{"id": f"call_{i + 1}", "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)}}
           for i, (name, args) in enumerate(calls)]
    return httpx.Response(200, json=completion(
        {"role": "assistant", "content": None, "tool_calls": tcs}, "tool_calls"))


class FakeOpenAI:
    def __init__(self, replies):
        self.replies, self.requests = list(replies), []

    def __call__(self, request):
        self.requests.append(json.loads(request.content))
        if not self.replies:
            return httpx.Response(500, json={"error": {"message": "unexpected extra model call"}})
        return self.replies.pop(0)


SERVICE = [None]

api_app = FastAPI()
api_app.include_router(agent_routes.router)
api_app.include_router(routine_routes.router)
api_app.include_router(obs_routes.router)
api_app.dependency_overrides[get_db] = db_dep
api_app.dependency_overrides[agent_routes.get_agent_service] = lambda: SERVICE[0]
client = TestClient(api_app)


def reset():
    CALLS.clear()
    FAIL_STATUS[0] = False
    LEVELS.clear()
    LEVELS.update(DEFAULT_LEVELS)
    clock_now[0] = 0.0
    with Session() as db:
        for model in (AgentWorkflowStep, AgentWorkflow, Routine, Task, AutomationLog):
            db.query(model).delete()
        db.commit()


def build(*replies):
    reset()
    fake = FakeOpenAI(replies)
    settings = AISettings(openai_api_key="sk-test", openai_model="test-model", openai_max_retries=0)
    ai = OpenAIService(settings, http_client=httpx.Client(transport=httpx.MockTransport(fake)))
    SERVICE[0] = ag.AgentService(ai, registry=REGISTRY, store=ag.PendingStore(clock=tick_clock))
    return fake


def ask(message, conversation="default"):
    return client.post("/api/ai/agent", json={"message": message, "conversation_id": conversation})


def confirm(confirmation_id, yes=True):
    return client.post("/api/ai/agent/confirm",
                       json={"confirmation_id": confirmation_id, "confirmed": yes})


def make_routine(name, steps):
    payload = {"name": name, "steps": [{"action": action, "arguments": args} for action, args in steps]}
    r = client.post("/api/routines", json=payload)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def run_routine(routine_id):
    return client.post(f"/api/routines/{routine_id}/run")


def latest_execution():
    r = client.get("/api/observability/executions?limit=1")
    assert r.status_code == 200 and r.json(), r.text
    return r.json()[0]


def obs_detail(execution_id):
    return client.get(f"/api/observability/executions/{execution_id}")


def obs_replay(execution_id):
    return client.post(f"/api/observability/executions/{execution_id}/replay")


def summary():
    r = client.get("/api/observability/summary")
    assert r.status_code == 200, r.text
    return r.json()


# ============================================================
# Scenario A — migration + telemetry recording
# ============================================================
old = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
with old.begin() as conn:
    conn.execute(text(
        "CREATE TABLE agent_workflows ("
        "execution_id VARCHAR(64) PRIMARY KEY, thread_id VARCHAR(64) NOT NULL, "
        "conversation_id VARCHAR(64) NOT NULL DEFAULT 'default', "
        "status VARCHAR(30) NOT NULL DEFAULT 'running', state_json TEXT NOT NULL DEFAULT '{}', "
        "routine_id INTEGER)"))
    conn.execute(text(
        "CREATE TABLE agent_workflow_steps ("
        "id INTEGER PRIMARY KEY, execution_id VARCHAR(64) NOT NULL, step_index INTEGER NOT NULL, "
        "action VARCHAR(100) NOT NULL, signature VARCHAR(64) NOT NULL, "
        "status VARCHAR(20) NOT NULL DEFAULT 'started')"))
    conn.execute(text(
        "INSERT INTO agent_workflows (execution_id, thread_id, routine_id) "
        "VALUES ('keep-me', 't1', 7)"))
    conn.execute(text(
        "INSERT INTO agent_workflow_steps (execution_id, step_index, action, signature, status) "
        "VALUES ('keep-me', 1, 'get_system_status', 'sig', 'success')"))
ensure_workflow_schema(old)
ensure_workflow_schema(old)  # idempotent
wf_cols = {c["name"] for c in inspect(old).get_columns("agent_workflows")}
step_cols = {c["name"] for c in inspect(old).get_columns("agent_workflow_steps")}
with old.connect() as conn:
    kept_wf = conn.execute(text(
        "SELECT COUNT(*), MIN(source), MIN(routine_id) FROM agent_workflows")).one()
    kept_step = conn.execute(text(
        "SELECT COUNT(*), MIN(approval_required), MIN(status) FROM agent_workflow_steps")).one()
check("A1 old workflow DB is upgraded non-destructively and routine source backfilled",
      {"source", "replayed_from_execution_id", "duration_ms", "error_message"} <= wf_cols and
      {"telemetry_status", "duration_ms", "permission_level", "approval_required",
       "approval_granted", "approval_rejected", "error_message"} <= step_cols and
      kept_wf[0] == 1 and kept_wf[1] == "routine" and kept_wf[2] == 7 and
      kept_step[0] == 1 and kept_step[1] == 0 and kept_step[2] == "success",
      (sorted(wf_cols), sorted(step_cols), tuple(kept_wf), tuple(kept_step)))

# A2: completed chat run records source, latency, permission and steps
fake = build(tool_reply(("open_app", {"app_name": "chrome"}), ("get_system_status", {})),
             text_reply("Opened Chrome and checked the system."))
r = ask("open chrome and check system")
chat_exec = latest_execution()
check("A2 chat run is completed and tagged source=chat",
      r.status_code == 200 and r.json()["status"] == "completed" and
      chat_exec["source"] == "chat" and chat_exec["status"] == "completed" and
      chat_exec["replayed_from_execution_id"] is None and chat_exec["duration_ms"] > 0 and
      CALLS == [("open_app", "chrome"), ("get_system_status", None)],
      (r.status_code, r.json(), chat_exec, CALLS))
check("A3 chat steps record latency, permission 1 and completed status",
      len(chat_exec["steps"]) == 2 and
      [s["tool_name"] for s in chat_exec["steps"]] == ["open_app", "get_system_status"] and
      all(s["status"] == "completed" and s["permission_level"] == 1 and
          s["duration_ms"] > 0 and s["error_message"] is None and
          not s["approval_required"] for s in chat_exec["steps"]),
      chat_exec["steps"])

# A4: routine run records source=routine and latency without model calls
fake = build()
rid = make_routine("Obs One Click", [("open_app", {"app_name": "chrome"}),
                                     ("get_system_status", {})])
r = run_routine(rid)
routine_exec = obs_detail(r.json().get("execution_id", "missing")).json()
check("A4 routine run records source=routine with step telemetry",
      r.status_code == 200 and routine_exec["source"] == "routine" and
      routine_exec["status"] == "completed" and routine_exec["duration_ms"] > 0 and
      routine_exec["routine_id"] == rid and len(routine_exec["steps"]) == 2 and
      all(s["status"] == "completed" and s["permission_level"] == 1 and
          s["duration_ms"] > 0 for s in routine_exec["steps"]) and
      CALLS == [("open_app", "chrome"), ("get_system_status", None)],
      (r.status_code, routine_exec, CALLS))

# A5: failed step has error_message and failed execution is reported
FAIL_STATUS[0] = True
fake = build()
rid = make_routine("Obs Failing", [("get_system_status", {}),
                                   ("open_app", {"app_name": "chrome"})])
FAIL_STATUS[0] = True
r = run_routine(rid)
failed_exec = obs_detail(r.json().get("execution_id", "missing")).json()
FAIL_STATUS[0] = False
check("A5 failed step records status=failed, error_message and failed execution",
      r.status_code == 200 and failed_exec["source"] == "routine" and
      failed_exec["status"] == "failed" and
      failed_exec["steps"][0]["status"] == "failed" and
      failed_exec["steps"][0]["error_message"] == "Sensor error" and
      failed_exec["steps"][0]["duration_ms"] > 0 and
      failed_exec["steps"][1]["status"] == "completed" and
      "Sensor error" in (failed_exec["error_message"] or ""),
      failed_exec)

# A6: Level 2 pause -> approve telemetry
fake = build(tool_reply(("close_app", {"app_name": "notepad"})), text_reply("Closed Notepad."))
r = ask("close notepad")
paused_exec = latest_execution()
cid = r.json()["pending_action"]["confirmation_id"]
paused_ok = (paused_exec["status"] == "paused_for_approval" and
             paused_exec["steps"][0]["status"] == "paused_for_approval" and
             paused_exec["steps"][0]["permission_level"] == 2 and
             paused_exec["steps"][0]["approval_required"] is True and
             paused_exec["steps"][0]["approval_granted"] is False and
             paused_exec["steps"][0]["approval_rejected"] is False and
             paused_exec["pending_action"] is not None and CALLS == [])
r2 = confirm(cid, True)
resumed_exec = obs_detail(paused_exec["execution_id"]).json()
check("A6 Level 2 pause and approval are recorded per step",
      paused_ok and r2.status_code == 200 and r2.json()["status"] == "executed" and
      resumed_exec["status"] == "completed" and
      resumed_exec["steps"][0]["status"] == "completed" and
      resumed_exec["steps"][0]["approval_required"] is True and
      resumed_exec["steps"][0]["approval_granted"] is True and
      resumed_exec["steps"][0]["approval_rejected"] is False and
      resumed_exec["steps"][0]["permission_level"] == 2 and
      CALLS == [("close_app", "notepad")],
      (paused_exec, r2.text, resumed_exec, CALLS))

# A7: Level 2 cancellation telemetry
fake = build(tool_reply(("close_app", {"app_name": "notepad"})))
r = ask("close notepad")
cid = r.json()["pending_action"]["confirmation_id"]
exec_id = latest_execution()["execution_id"]
r2 = confirm(cid, False)
cancelled_exec = obs_detail(exec_id).json()
check("A7 cancelled approval records status=cancelled and rejected flag",
      r2.status_code == 200 and cancelled_exec["status"] == "cancelled" and
      cancelled_exec["steps"][0]["status"] == "cancelled" and
      cancelled_exec["steps"][0]["approval_required"] is True and
      cancelled_exec["steps"][0]["approval_granted"] is False and
      cancelled_exec["steps"][0]["approval_rejected"] is True and
      cancelled_exec["pending_action"] is None and CALLS == [],
      (r2.text, cancelled_exec, CALLS))

# A8: Level 3 blocked telemetry
fake = build(tool_reply(("restricted_tool", {"path": "C:/secret.txt"})))
r = ask("run restricted tool")
blocked_exec = latest_execution()
check("A8 Level 3 block records status=blocked, permission 3 and error details",
      r.status_code == 200 and r.json()["status"] == "blocked" and
      blocked_exec["status"] == "blocked" and
      blocked_exec["steps"][0]["status"] == "blocked" and
      blocked_exec["steps"][0]["permission_level"] == 3 and
      "restricted" in (blocked_exec["steps"][0]["error_message"] or "").lower() and
      blocked_exec["steps"][0]["approval_required"] is False and
      blocked_exec["pending_action"] is None and CALLS == [],
      (r.json(), blocked_exec, CALLS))

# ============================================================
# Scenario B — summary calculations, filters and traces
# ============================================================
reset()
t0 = datetime(2026, 12, 18, 10, 0, 0, tzinfo=timezone.utc)


def seed_execution(eid, source, status, duration_ms, runs, steps, *, created, routine_id=None,
                   pending_action=None, error_message=None):
    state = {"source": source, "command": f"cmd {eid}", "runs": runs, "queue": [],
             "pending_action": pending_action}
    with Session() as db:
        db.add(AgentWorkflow(
            execution_id=eid, thread_id=eid, conversation_id="default", status=status,
            state_json=json.dumps(state), source=source, routine_id=routine_id,
            routine_name="Seed Routine" if routine_id else None,
            duration_ms=duration_ms, error_message=error_message,
            created_at=created, updated_at=created,
        ))
        for step in steps:
            db.add(AgentWorkflowStep(
                execution_id=eid, step_index=step["step_index"], action=step["action"],
                signature="sig", status=step["legacy_status"],
                telemetry_status=step["telemetry_status"], duration_ms=step["duration_ms"],
                permission_level=step["permission_level"],
                approval_required=step.get("approval_required", False),
                approval_granted=step.get("approval_granted", False),
                approval_rejected=step.get("approval_rejected", False),
                error_message=step.get("error_message"),
            ))
        db.commit()


seed_execution(
    "ex_c1", "chat", "reply", 100,
    [{"action": "open_app", "arguments": {"app_name": "chrome"}, "status": "success", "message": "ok"},
     {"action": "get_system_status", "arguments": {}, "status": "success", "message": "ok"}],
    [{"step_index": 1, "action": "open_app", "legacy_status": "success",
      "telemetry_status": "completed", "duration_ms": 40, "permission_level": 1},
     {"step_index": 2, "action": "get_system_status", "legacy_status": "success",
      "telemetry_status": "completed", "duration_ms": 60, "permission_level": 1}],
    created=t0,
)
seed_execution(
    "ex_c2", "chat", "completed", 300,
    [{"action": "close_app", "arguments": {"app_name": "notepad"}, "status": "success", "message": "ok"}],
    [{"step_index": 1, "action": "close_app", "legacy_status": "success",
      "telemetry_status": "completed", "duration_ms": 200, "permission_level": 2,
      "approval_required": True, "approval_granted": True}],
    created=t0 + timedelta(seconds=1),
)
seed_execution(
    "ex_r1", "routine", "failed", 500,
    [{"action": "get_system_status", "arguments": {}, "status": "failed", "message": "Sensor error"},
     {"action": "open_app", "arguments": {"app_name": "chrome"}, "status": "success", "message": "ok"}],
    [{"step_index": 1, "action": "get_system_status", "legacy_status": "failed",
      "telemetry_status": "failed", "duration_ms": 100, "permission_level": 1,
      "error_message": "Sensor error"},
     {"step_index": 2, "action": "open_app", "legacy_status": "success",
      "telemetry_status": "completed", "duration_ms": 100, "permission_level": 1}],
    created=t0 + timedelta(seconds=2), routine_id=3, error_message="Sensor error",
)
seed_execution(
    "ex_b1", "routine", "blocked", 20,
    [{"action": "restricted_tool", "arguments": {"path": "C:/x"}, "status": "blocked",
      "message": "Restricted"}],
    [{"step_index": 1, "action": "restricted_tool", "legacy_status": "blocked",
      "telemetry_status": "blocked", "duration_ms": 5, "permission_level": 3,
      "error_message": "Restricted"}],
    created=t0 + timedelta(seconds=3), routine_id=4, error_message="Restricted",
)
seed_execution(
    "ex_p1", "chat", "awaiting_approval", 50,
    [{"action": "close_app", "arguments": {"app_name": "notepad"},
      "status": "confirmation_required", "message": "Confirmation required",
      "permission_level": "LEVEL_2_CONFIRMATION"}],
    [{"step_index": 1, "action": "close_app", "legacy_status": "paused_for_approval",
      "telemetry_status": "paused_for_approval", "duration_ms": 10, "permission_level": 2,
      "approval_required": True}],
    created=t0 + timedelta(seconds=4), routine_id=None,
    pending_action={"confirmation_id": "cid_seed", "action": "close_app",
                    "arguments": {"app_name": "notepad"}, "description": "close app (app_name=notepad)",
                    "permission_level": "LEVEL_2_CONFIRMATION", "expires_in_seconds": 300},
)
seed_execution(
    "ex_x1", "chat", "cancelled", 80,
    [{"action": "close_app", "arguments": {"app_name": "notepad"}, "status": "cancelled",
      "message": "Cancelled by you."}],
    [{"step_index": 1, "action": "close_app", "legacy_status": "cancelled",
      "telemetry_status": "cancelled", "duration_ms": 0, "permission_level": 2,
      "approval_required": True, "approval_rejected": True}],
    created=t0 + timedelta(seconds=5),
)

s = summary()
tools_by_name = {t["tool_name"]: t for t in s["tools"]}
check("B1 summary KPIs and workflow averages are calculated from telemetry",
      s["total_executions"] == 6 and s["completed_executions"] == 2 and
      s["success_rate"] == 33.33 and s["avg_workflow_duration_ms"] == 175.0 and
      s["approvals_required"] == 3 and s["approvals_approved"] == 1 and
      s["approvals_cancelled"] == 1 and s["level3_blocked"] == 1,
      s)
check("B2 per-tool calls, failures, success rate and avg latency are correct",
      tools_by_name["get_system_status"] == {
          "tool_name": "get_system_status", "calls": 2, "failures": 1,
          "success_rate": 50.0, "avg_latency_ms": 80.0} and
      tools_by_name["open_app"] == {
          "tool_name": "open_app", "calls": 2, "failures": 0,
          "success_rate": 100.0, "avg_latency_ms": 70.0} and
      tools_by_name["close_app"] == {
          "tool_name": "close_app", "calls": 1, "failures": 0,
          "success_rate": 100.0, "avg_latency_ms": 200.0} and
      "restricted_tool" not in tools_by_name and len(s["tools"]) == 3,
      s["tools"])

r = client.get("/api/observability/executions?status=failed")
failed_list = r.json()
check("B3 status filter returns failed executions",
      r.status_code == 200 and [x["execution_id"] for x in failed_list] == ["ex_r1"] and
      failed_list[0]["steps"][0]["error_message"] == "Sensor error",
      (r.status_code, failed_list))

r = client.get("/api/observability/executions?source=routine")
routine_list = r.json()
check("B4 source filter returns routine executions newest-first",
      r.status_code == 200 and
      [x["execution_id"] for x in routine_list] == ["ex_b1", "ex_r1"],
      routine_list)

r = client.get("/api/observability/executions?tool_name=close_app")
tool_list = r.json()
check("B5 tool filter returns executions containing that tool",
      r.status_code == 200 and
      [x["execution_id"] for x in tool_list] == ["ex_x1", "ex_p1", "ex_c2"],
      [x["execution_id"] for x in tool_list])

r = client.get("/api/observability/executions?source=chat&status=paused_for_approval&tool_name=close_app")
combo = r.json()
check("B6 combined filters narrow to the paused run and expose pending approval",
      r.status_code == 200 and len(combo) == 1 and combo[0]["execution_id"] == "ex_p1" and
      combo[0]["status"] == "paused_for_approval" and
      combo[0]["pending_action"]["confirmation_id"] == "cid_seed" and
      combo[0]["steps"][0]["status"] == "paused_for_approval" and
      combo[0]["steps"][0]["permission_level"] == 2,
      combo)

r = client.get("/api/observability/executions?status=bogus")
r2 = client.get("/api/observability/executions?source=bogus")
r3 = obs_detail("missing-execution")
check("B7 invalid filters are 422 and unknown execution is 404",
      r.status_code == 422 and r2.status_code == 422 and r3.status_code == 404,
      (r.status_code, r2.status_code, r3.status_code))

r = client.get("/api/observability/executions?limit=2")
check("B8 limit is respected and order is newest-first",
      r.status_code == 200 and [x["execution_id"] for x in r.json()] == ["ex_x1", "ex_p1"],
      r.json())


# ============================================================
# Scenario C — Safe Replay
# ============================================================
# C1: replay a completed chat execution without calling the model again
fake = build(tool_reply(("open_app", {"app_name": "chrome"}), ("get_system_status", {})),
             text_reply("Done."))
r = ask("open chrome and check system")
original = latest_execution()
original_id = original["execution_id"]
check("C1 original completed chat execution before replay",
      r.status_code == 200 and original["status"] == "completed" and
      original["source"] == "chat" and len(original["steps"]) == 2 and
      len(fake.requests) == 2 and
      CALLS == [("open_app", "chrome"), ("get_system_status", None)],
      (r.status_code, original, len(fake.requests), CALLS))
CALLS.clear()
r = obs_replay(original_id)
replayed = r.json()
check("C2 Safe Replay creates a linked replay execution without calling the model",
      r.status_code == 200 and replayed["execution_id"].startswith("replay_") and
      replayed["execution_id"] != original_id and replayed["source"] == "replay" and
      replayed["replayed_from_execution_id"] == original_id and
      replayed["status"] == "completed" and replayed["duration_ms"] > 0 and
      len(replayed["steps"]) == 2 and
      [s["status"] for s in replayed["steps"]] == ["completed", "completed"] and
      [s["permission_level"] for s in replayed["steps"]] == [1, 1] and
      all(s["duration_ms"] > 0 for s in replayed["steps"]) and
      CALLS == [("open_app", "chrome"), ("get_system_status", None)] and
      len(fake.requests) == 2,
      (r.status_code, replayed, CALLS, len(fake.requests)))
unchanged = obs_detail(original_id).json()
r = client.get("/api/observability/executions?source=replay")
replay_list = r.json()
check("C3 original execution is untouched and replay lineage is filterable",
      unchanged["source"] == "chat" and unchanged["status"] == "completed" and
      unchanged["replayed_from_execution_id"] is None and
      [x["execution_id"] for x in replay_list] == [replayed["execution_id"]] and
      summary()["total_executions"] == 2,
      (unchanged, replay_list, summary()))

# C4: replay a failed routine execution now that the tool is healthy
reset()
fake = build()
rid = make_routine("Replay Recovery", [("get_system_status", {}),
                                       ("open_app", {"app_name": "chrome"})])
FAIL_STATUS[0] = True
run = run_routine(rid)
failed_original = run.json()
FAIL_STATUS[0] = False
CALLS.clear()
r = obs_replay(failed_original["execution_id"])
replayed_failed = r.json()
check("C4 replay of a failed routine re-runs recorded steps to completion",
      failed_original["status"] == "failed" and r.status_code == 200 and
      replayed_failed["source"] == "replay" and
      replayed_failed["replayed_from_execution_id"] == failed_original["execution_id"] and
      replayed_failed["status"] == "completed" and
      [s["status"] for s in replayed_failed["steps"]] == ["completed", "completed"] and
      CALLS == [("get_system_status", None), ("open_app", "chrome")],
      (failed_original, r.status_code, replayed_failed, CALLS))

# C5: replay a completed Level 2 run pauses again for a fresh approval
fake = build(tool_reply(("close_app", {"app_name": "notepad"})), text_reply("Closed."))
ask_r = ask("close notepad")
orig_cid = ask_r.json()["pending_action"]["confirmation_id"]
orig_exec_id = latest_execution()["execution_id"]
confirm(orig_cid, True)
original_l2 = obs_detail(orig_exec_id).json()
CALLS.clear()
requests_before = len(fake.requests)
r = obs_replay(orig_exec_id)
replay_paused = r.json()
new_cid = (replay_paused.get("pending_action") or {}).get("confirmation_id")
check("C5 replay enforces Level 2 approval and makes no tool call before approval",
      original_l2["status"] == "completed" and r.status_code == 200 and
      replay_paused["source"] == "replay" and
      replay_paused["replayed_from_execution_id"] == orig_exec_id and
      replay_paused["status"] == "paused_for_approval" and
      bool(new_cid) and new_cid != orig_cid and
      replay_paused["steps"][0]["status"] == "paused_for_approval" and
      replay_paused["steps"][0]["permission_level"] == 2 and
      replay_paused["steps"][0]["approval_required"] is True and
      replay_paused["steps"][0]["approval_granted"] is False and
      CALLS == [] and len(fake.requests) == requests_before,
      (r.status_code, replay_paused, CALLS, requests_before, len(fake.requests)))
old_token = confirm(orig_cid, True)
r = confirm(new_cid, True)
replay_done = obs_detail(replay_paused["execution_id"]).json()
dup_token = confirm(new_cid, True)
check("C6 replay approval uses the existing one-time confirm endpoint and completes",
      old_token.status_code == 404 and r.status_code == 200 and
      r.json()["status"] == "executed" and dup_token.status_code == 404 and
      replay_done["status"] == "completed" and
      replay_done["steps"][0]["status"] == "completed" and
      replay_done["steps"][0]["approval_required"] is True and
      replay_done["steps"][0]["approval_granted"] is True and
      replay_done["steps"][0]["approval_rejected"] is False and
      CALLS == [("close_app", "notepad")],
      (old_token.status_code, r.status_code, r.text, dup_token.status_code, replay_done, CALLS))

# C7: replay approval cancellation stops without running the tool
CALLS.clear()
r = obs_replay(orig_exec_id)
paused_again = r.json()
cancel_cid = paused_again["pending_action"]["confirmation_id"]
r = confirm(cancel_cid, False)
cancelled_replay = obs_detail(paused_again["execution_id"]).json()
check("C7 cancelling a replay approval never runs the tool and records cancellation",
      r.status_code == 200 and r.json()["status"] == "rejected" and
      cancelled_replay["source"] == "replay" and
      cancelled_replay["replayed_from_execution_id"] == orig_exec_id and
      cancelled_replay["status"] == "cancelled" and
      cancelled_replay["steps"][0]["status"] == "cancelled" and
      cancelled_replay["steps"][0]["approval_rejected"] is True and
      cancelled_replay["steps"][0]["approval_granted"] is False and
      CALLS == [],
      (r.status_code, r.text, cancelled_replay, CALLS))

# C8: permission changes after the original run are revalidated on replay
fake = build(tool_reply(("open_app", {"app_name": "chrome"})), text_reply("Opened."))
ask("open chrome")
orig_l1 = latest_execution()
CALLS.clear()
LEVELS["open_app"] = 3
try:
    r = obs_replay(orig_l1["execution_id"])
    blocked_replay = r.json()
finally:
    LEVELS["open_app"] = 1
check("C8 replay revalidates permissions and blocks a newly Level 3 action",
      orig_l1["status"] == "completed" and r.status_code == 200 and
      blocked_replay["source"] == "replay" and
      blocked_replay["replayed_from_execution_id"] == orig_l1["execution_id"] and
      blocked_replay["status"] == "blocked" and
      blocked_replay["steps"][0]["status"] == "blocked" and
      blocked_replay["steps"][0]["permission_level"] == 3 and
      "restricted" in (blocked_replay["steps"][0]["error_message"] or "").lower() and
      blocked_replay["pending_action"] is None and CALLS == [],
      (r.status_code, blocked_replay, CALLS))

# C9: replaying an originally blocked execution stays blocked
fake = build(tool_reply(("restricted_tool", {"path": "C:/secret.txt"})))
ask("run restricted tool")
orig_blocked = latest_execution()
CALLS.clear()
r = obs_replay(orig_blocked["execution_id"])
blocked_again = r.json()
check("C9 replaying a blocked execution never bypasses Level 3",
      orig_blocked["status"] == "blocked" and r.status_code == 200 and
      blocked_again["status"] == "blocked" and blocked_again["source"] == "replay" and
      blocked_again["replayed_from_execution_id"] == orig_blocked["execution_id"] and
      blocked_again["steps"][0]["status"] == "blocked" and
      blocked_again["steps"][0]["permission_level"] == 3 and CALLS == [],
      (r.status_code, blocked_again, CALLS))

# C10: replay guards: active/paused, unknown, and no-step executions
fake = build(tool_reply(("close_app", {"app_name": "notepad"})))
r = ask("close notepad")
paused_original_id = latest_execution()["execution_id"]
r_paused = obs_replay(paused_original_id)
r_missing = obs_replay("replay_missing")
fake = build(text_reply("Just a reply with no tool."))
ask("hello")
no_step_exec = latest_execution()
r_no_steps = obs_replay(no_step_exec["execution_id"])
check("C10 active/paused, unknown and step-less executions are refused for replay",
      r_paused.status_code == 409 and r_missing.status_code == 404 and
      no_step_exec["status"] == "completed" and r_no_steps.status_code == 409,
      (r_paused.status_code, r_paused.text, r_missing.status_code,
       no_step_exec, r_no_steps.status_code, r_no_steps.text))

print("\nALL PASSED" if not failed else f"\n{failed} FAILED")
sys.exit(1 if failed else 0)
