"""Offline test for Phase 4 Step 3: Smart Routines / 1-click modes.

No Groq call, no internet, no real app launch, no filesystem change.
Real SQLAlchemy models, routes, permission hook and workflow store are used;
tools are deterministic in-memory mocks.

Scenarios:
    A  routines table, startup migration and built-in seeding
    B  routine CRUD API and validation
    C  execution: Level 1 / Level 2 approval / Level 3 block / cancel / restart
    D  AI tools list_routines / run_routine and the chat -> routine approval handoff

Run from the backend folder:  python tests/check_ai_step6.py
"""
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, inspect, select, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models  # noqa: F401  (registers every table)
from app.ai import agent_service as ag
from app.ai.ai_settings import AISettings
from app.ai.openai_service import OpenAIService
from app.ai.routine_tools import ROUTINE_REGISTRY, run_routine_tool
from app.ai.workflow_store import ensure_schema as ensure_workflow_schema
from app.automation import executor as ex
from app.automation.registry import TOOL_REGISTRY
from app.database import Base, get_db
from app.models.agent_message import AgentMessage
from app.models.agent_workflow import AgentWorkflow, AgentWorkflowStep
from app.models.automation_log import AutomationLog
from app.models.routine import Routine
from app.models.task import Task
from app.routes import agent_routes
from app.routes import routines as routine_routes
from app.services.routine_service import (
    BUILTIN_ROUTINES,
    ensure_schema as ensure_routine_schema,
    parse_steps,
    seed_builtins,
)

# ---------- in-memory DB (same schemas as production) ----------
engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Base.metadata.create_all(engine)
ensure_routine_schema(engine)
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


def list_running_apps():
    CALLS.append(("list_running_apps", None))
    return {"success": True, "message": "2 apps running"}


REGISTRY = {f.__name__: f for f in (open_app, close_app, get_system_status, list_running_apps)}
LEVELS = {"close_app": 2}


def fake_permission(action, confirmed=False):
    level = LEVELS.get(action, 1)
    if level == 1:
        return {"level": "LEVEL_1_SAFE", "allowed": True, "requires_confirmation": False, "message": "ok"}
    if level == 2:
        return {"level": "LEVEL_2_CONFIRMATION", "allowed": confirmed,
                "requires_confirmation": not confirmed, "message": "Confirmation required"}
    return {"level": "LEVEL_3_RESTRICTED", "allowed": False,
            "requires_confirmation": False, "message": "Restricted action"}


ex.check_permission = fake_permission
ex.get_tool = lambda name: REGISTRY[name]


def build_service():
    settings = AISettings(openai_api_key="sk-test", openai_model="test-model", openai_max_retries=0)
    return ag.AgentService(OpenAIService(settings), registry=REGISTRY, store=ag.PendingStore())


SERVICE = [build_service()]

api_app = FastAPI()
api_app.include_router(routine_routes.router)
api_app.include_router(agent_routes.router)
api_app.dependency_overrides[get_db] = db_dep
api_app.dependency_overrides[agent_routes.get_agent_service] = lambda: SERVICE[0]
client = TestClient(api_app)


def reset():
    CALLS.clear()
    FAIL_STATUS[0] = False
    with Session() as db:
        for model in (Routine, Task, AgentWorkflow, AgentWorkflowStep, AgentMessage, AutomationLog):
            db.query(model).delete()
        db.commit()


def routine_rows():
    with Session() as db:
        return list(db.scalars(select(Routine).order_by(Routine.id)).all())


def unique_columns(table):
    insp = inspect(engine)
    cols = {tuple(c["column_names"]) for c in insp.get_unique_constraints(table)}
    cols |= {tuple(i["column_names"]) for i in insp.get_indexes(table) if i.get("unique")}
    return cols


def make_routine(name, steps):
    payload = {"name": name,
               "steps": [{"action": action, "arguments": args} for action, args in steps]}
    response = client.post("/api/routines", json=payload)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def run_routine(routine_id):
    return client.post(f"/api/routines/{routine_id}/run")


def confirm(confirmation_id, yes=True):
    return client.post("/api/ai/agent/confirm",
                       json={"confirmation_id": confirmation_id, "confirmed": yes})


def execution(execution_id):
    return client.get(f"/api/routines/executions/{execution_id}")


def step_statuses(payload):
    return [step["status"] for step in payload["steps"]]


def counts():
    return Counter(name for name, _ in CALLS)


# ---------- fake model transport (no Groq call, no internet) ----------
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


def use_chat_ai(*replies):
    """Replace the chat service with a fake model, keeping the same SQLite DB."""
    fake = FakeOpenAI(replies)
    settings = AISettings(openai_api_key="sk-test", openai_model="test-model", openai_max_retries=0)
    ai = OpenAIService(settings, http_client=httpx.Client(transport=httpx.MockTransport(fake)))
    SERVICE[0] = ag.AgentService(ai, registry=REGISTRY, store=ag.PendingStore())
    return fake


def ask(message, conversation="default"):
    return client.post("/api/ai/agent", json={"message": message, "conversation_id": conversation})



# ============================================================
# Scenario A — storage, migration and seeding
# ============================================================
reset()
routine_cols = {c["name"] for c in inspect(engine).get_columns("routines")}
required = {"id", "name", "name_key", "description", "icon", "category",
            "steps_json", "is_builtin", "created_at", "updated_at"}

# Simulate a Phase 4 Step 2 database: agent_workflows without the new columns.
old = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
with old.begin() as conn:
    conn.execute(text("CREATE TABLE agent_workflows ("
                      "execution_id VARCHAR(64) PRIMARY KEY, thread_id VARCHAR(64) NOT NULL)"))
    conn.execute(text("INSERT INTO agent_workflows (execution_id, thread_id) VALUES ('keep-me', 't1')"))
ensure_workflow_schema(old)
old_cols = {c["name"] for c in inspect(old).get_columns("agent_workflows")}
with old.connect() as conn:
    kept = conn.execute(text("SELECT COUNT(*) FROM agent_workflows")).scalar()

check("A1 routines table + workflow columns exist (old DB upgraded in place)",
      required <= routine_cols and ("name_key",) in unique_columns("routines") and
      {"routine_id", "routine_name"} <= old_cols and kept == 1,
      (sorted(required - routine_cols), unique_columns("routines"), sorted(old_cols), kept))

reset()
with Session() as db:
    added = seed_builtins(db)
rows = routine_rows()
check("A2 empty database seeds exactly the four built-ins",
      added == len(BUILTIN_ROUTINES) == 4 and len(rows) == 4 and
      [r.name for r in rows] == [b["name"] for b in BUILTIN_ROUTINES] and
      all(r.is_builtin and r.name_key == r.name.casefold() and parse_steps(r) for r in rows),
      [(r.name, r.is_builtin, len(parse_steps(r))) for r in rows])

ids_before = [r.id for r in rows]
with Session() as db:
    added_again = seed_builtins(db)
rows_again = routine_rows()
check("A3 seeding again is a no-op (no duplicates, ids unchanged)",
      added_again == 0 and len(rows_again) == 4 and [r.id for r in rows_again] == ids_before,
      (added_again, len(rows_again)))

with Session() as db:
    db.add(Routine(name="My Custom", name_key="my custom", description="mine",
                   icon="sparkles", category="general", steps_json="[]", is_builtin=False))
    db.add(Task(title="Keep me"))
    db.commit()
    reseeded = seed_builtins(db)
with Session() as db:
    custom = db.scalars(select(Routine).where(Routine.name == "My Custom")).first()
    task = db.scalars(select(Task).where(Task.title == "Keep me")).first()
    builtin_count = db.scalar(
        select(func.count()).select_from(Routine).where(Routine.is_builtin.is_(True))) or 0
check("A4 re-seeding preserves custom routines and other tables",
      reseeded == 0 and custom is not None and task is not None and builtin_count == 4,
      (reseeded, custom is not None, task is not None, builtin_count))

# ============================================================
# Scenario B — CRUD API and validation
# ============================================================
reset()
with Session() as db:
    seed_builtins(db)

r = client.get("/api/routines")
rows = r.json()
check("B5 built-ins are listed first with computed levels",
      r.status_code == 200 and len(rows) == 4 and all(x["is_builtin"] for x in rows) and
      [x["name"] for x in rows] == [b["name"] for b in BUILTIN_ROUTINES] and
      all(x["available"] and x["level"] == "LEVEL_1_SAFE" and x["step_count"] >= 2
          for x in rows),
      rows)

payload = {
    "name": "  Deep   Work ",
    "description": "  Close distractions and open the editor ",
    "icon": "target",
    "category": "focus",
    "steps": [
        {"action": "close_app", "arguments": {"app_name": "notepad"}},
        {"action": "open_app", "arguments": {"app_name": "VS Code"}},
    ],
}
r = client.post("/api/routines", json=payload)
data = r.json()
check("B6 custom routine is created, normalised and Level 2 aware",
      r.status_code == 201 and data["name"] == "Deep Work" and data["is_builtin"] is False and
      data["description"] == "Close distractions and open the editor" and
      data["level"] == "LEVEL_2_CONFIRMATION" and data["available"] is True and
      [s["action"] for s in data["steps"]] == ["close_app", "open_app"] and
      data["steps"][0]["arguments"] == {"app_name": "notepad"} and
      data["steps"][1]["arguments"] == {"app_name": "vscode"} and
      data["steps"][0]["label"] == "Close Notepad" and
      data["steps"][1]["label"] == "Open VS Code",
      data)
custom_id = data["id"]

r = client.put(f"/api/routines/{custom_id}",
               json={"name": "Deep Work 2", "steps": [{"action": "get_system_status", "arguments": {}}]})
data = r.json()
check("B7 update replaces fields and re-validates steps",
      r.status_code == 200 and data["name"] == "Deep Work 2" and data["step_count"] == 1 and
      data["level"] == "LEVEL_1_SAFE" and data["steps"][0]["action"] == "get_system_status" and
      data["steps"][0]["label"] == "Check system status" and
      client.get(f"/api/routines/{custom_id}").json()["name"] == "Deep Work 2",
      data)

r = client.delete(f"/api/routines/{custom_id}")
gone = client.get(f"/api/routines/{custom_id}")
check("B8 custom routine can be deleted",
      r.status_code == 204 and gone.status_code == 404 and len(client.get("/api/routines").json()) == 4,
      (r.status_code, gone.status_code))

builtin = client.get("/api/routines").json()[0]
upd = client.put(f"/api/routines/{builtin['id']}", json={"name": "Hijacked"})
dele = client.delete(f"/api/routines/{builtin['id']}")
after = client.get("/api/routines").json()
check("B9 built-ins cannot be edited or deleted",
      upd.status_code == 403 and dele.status_code == 403 and len(after) == 4 and
      after[0]["name"] == builtin["name"] and after[0]["step_count"] == builtin["step_count"],
      (upd.status_code, dele.status_code))

codes = [
    client.get("/api/routines/999999").status_code,
    client.put("/api/routines/999999", json={"name": "Nope"}).status_code,
    client.delete("/api/routines/999999").status_code,
]
check("B10 unknown routine ids return 404", codes == [404, 404, 404], codes)

bad_payloads = [
    {"name": "Bad 1", "steps": [{"action": "not_a_tool", "arguments": {}}]},
    {"name": "Bad 2", "steps": [{"action": "run_shell", "arguments": {}}]},
    {"name": "Bad 3", "steps": [{"action": "delete_file", "arguments": {"path": "x"}}]},
    {"name": "Bad 4", "steps": [{"action": "open_app", "arguments": {}}]},
    {"name": "Bad 5", "steps": [{"action": "open_app", "arguments": {"app_name": "chrome", "nope": 1}}]},
    {"name": "Bad 6", "steps": [{"action": "open_app", "arguments": {"app_name": "malware"}}]},
    {"name": "Bad 7", "steps": []},
    {"name": "Bad 8", "steps": [{"action": "get_system_status", "arguments": {}}] * 13},
]
codes = [client.post("/api/routines", json=p).status_code for p in bad_payloads]
check("B11 unknown, unsafe, malformed or oversized steps are rejected",
      codes == [422] * len(bad_payloads) and len(client.get("/api/routines").json()) == 4, codes)

dup_builtin = client.post("/api/routines",
                          json={"name": "coding mode", "steps": [{"action": "get_system_status"}]})
created = client.post("/api/routines",
                      json={"name": "Unique Name", "steps": [{"action": "get_system_status"}]}).json()
renamed = client.put(f"/api/routines/{created['id']}", json={"name": "CODING MODE"})
second = client.post("/api/routines",
                     json={"name": "unique name", "steps": [{"action": "get_system_status"}]})
check("B12 duplicate names are rejected case-insensitively",
      dup_builtin.status_code == 409 and renamed.status_code == 409 and second.status_code == 409,
      (dup_builtin.status_code, renamed.status_code, second.status_code))

r = client.get("/api/routines/tools")
tools = r.json()
by_name = {t["name"]: t for t in tools}
check("B13 tool catalog exposes the real registry only",
      r.status_code == 200 and len(tools) == len(TOOL_REGISTRY) and
      all(t["allowed"] and t["level"] != "LEVEL_3_RESTRICTED" for t in tools) and
      {"list_routines", "run_routine", "run_shell", "delete_file"}.isdisjoint(by_name) and
      by_name["close_app"]["level"] == "LEVEL_2_CONFIRMATION" and
      {"chrome", "vscode", "notepad", "explorer"} <= set(by_name["open_app"]["app_choices"]) and
      any(a["name"] == "app_name" and a["required"] for a in by_name["open_app"]["args"]) and
      by_name["get_system_status"]["args"] == [],
      (r.status_code, len(tools)))

# ============================================================
# Scenario C — execution through the existing workflow graph
# ============================================================
reset()
rid = make_routine("Level One Run",
                   [("open_app", {"app_name": "chrome"}), ("get_system_status", {})])
r = run_routine(rid)
data = r.json()
with Session() as db:
    workflow = db.get(AgentWorkflow, data["execution_id"])
    receipts = db.scalars(select(AgentWorkflowStep)).all()
check("C14 Level 1 routine runs in order and is persisted",
      r.status_code == 200 and data["status"] == "completed" and
      step_statuses(data) == ["completed", "completed"] and
      data["current_step"] == data["total_steps"] == 2 and
      data["steps"][0]["label"] == "Open Google Chrome" and
      data["steps"][1]["label"] == "Check system status" and
      data["pending_action"] is None and
      CALLS == [("open_app", "chrome"), ("get_system_status", None)] and
      workflow is not None and workflow.routine_id == rid and
      workflow.routine_name == "Level One Run" and workflow.conversation_id == "routines" and
      len(receipts) == 2 and all(x.status == "success" for x in receipts),
      (r.status_code, data, CALLS))

reset()
rid = make_routine("Level Two Run",
                   [("close_app", {"app_name": "notepad"}), ("get_system_status", {})])
data = run_routine(rid).json()
cid = (data.get("pending_action") or {}).get("confirmation_id")
check("C15 Level 2 routine pauses before running anything",
      data["status"] == "waiting_for_approval" and
      step_statuses(data) == ["waiting_confirmation", "pending"] and
      data["current_step"] == 1 and data["total_steps"] == 2 and bool(cid) and
      data["pending_action"]["action"] == "close_app" and
      data["pending_action"]["arguments"] == {"app_name": "notepad"} and CALLS == [],
      data)

r = confirm(cid, True)
confirmed = r.json()
resumed = execution(data["execution_id"]).json()
check("C16 the existing /confirm endpoint resumes the routine to completion",
      r.status_code == 200 and confirmed["status"] == "executed" and
      confirmed["requires_confirmation"] is False and confirmed["pending_action"] is None and
      resumed["status"] == "completed" and
      step_statuses(resumed) == ["completed", "completed"] and
      CALLS == [("close_app", "notepad"), ("get_system_status", None)],
      (r.status_code, confirmed, resumed))

reset()
rid = make_routine("Cancel Run",
                   [("open_app", {"app_name": "chrome"}), ("close_app", {"app_name": "notepad"}),
                    ("get_system_status", {})])
data = run_routine(rid).json()
r = confirm(data["pending_action"]["confirmation_id"], False)
cancelled = execution(data["execution_id"]).json()
check("C17 cancelling stops the whole routine and skips the rest",
      r.status_code == 200 and r.json()["status"] == "rejected" and
      cancelled["status"] == "cancelled" and
      step_statuses(cancelled) == ["completed", "cancelled", "skipped"] and
      CALLS == [("open_app", "chrome")] and
      ("close_app", "notepad") not in CALLS and ("get_system_status", None) not in CALLS,
      (cancelled, CALLS))

reset()
rid = make_routine("Policy Change",
                   [("open_app", {"app_name": "chrome"}), ("get_system_status", {})])


def restricted_permission(action, confirmed=False):
    if action == "open_app":
        return {"level": "LEVEL_3_RESTRICTED", "allowed": False,
                "requires_confirmation": False, "message": "Restricted by updated policy"}
    return fake_permission(action, confirmed)


ex.check_permission = restricted_permission
try:
    data = run_routine(rid).json()
finally:
    ex.check_permission = fake_permission
check("C18 a newly restricted action is blocked by the graph, never executed",
      data["status"] == "blocked" and step_statuses(data) == ["blocked", "skipped"] and
      CALLS == [] and data["pending_action"] is None, data)

reset()
rid = make_routine("Restart Run",
                   [("close_app", {"app_name": "notepad"}), ("get_system_status", {})])
data = run_routine(rid).json()
cid = data["pending_action"]["confirmation_id"]
SERVICE[0] = build_service()  # brand-new service, same SQLite database = backend restart
before = execution(data["execution_id"]).json()
r = confirm(cid, True)
after = execution(data["execution_id"]).json()
check("C19 a paused routine survives a restart and still resumes",
      before["status"] == "waiting_for_approval" and
      step_statuses(before) == ["waiting_confirmation", "pending"] and
      r.status_code == 200 and after["status"] == "completed" and
      step_statuses(after) == ["completed", "completed"] and
      CALLS == [("close_app", "notepad"), ("get_system_status", None)],
      (before, after, CALLS))

reset()
rid = make_routine("One Time", [("close_app", {"app_name": "notepad"})])
data = run_routine(rid).json()
cid = data["pending_action"]["confirmation_id"]
first = confirm(cid, True)
before_calls = len(CALLS)
duplicate = confirm(cid, True)
unknown = execution("routine_missing")
check("C20 approvals stay one-time and unknown executions return 404",
      first.status_code == 200 and duplicate.status_code == 404 and
      before_calls == 1 and len(CALLS) == 1 and
      execution(data["execution_id"]).json()["status"] == "completed" and
      unknown.status_code == 404,
      (first.status_code, duplicate.status_code, CALLS, unknown.status_code))

r = client.get("/api/routines/executions?limit=5")
items = r.json()
with Session() as db:
    dashboard_row = db.get(AgentWorkflow, data["execution_id"])
check("C21 the execution list is newest-first and dashboard-scoped",
      r.status_code == 200 and len(items) == 1 and
      items[0]["execution_id"] == data["execution_id"] and
      items[0]["routine_name"] == "One Time" and items[0]["total_steps"] == 1 and
      items[0]["status"] == "completed" and
      dashboard_row is not None and dashboard_row.conversation_id == "routines",
      (r.status_code, items))

reset()
FAIL_STATUS[0] = True
rid = make_routine("Failing Step",
                   [("get_system_status", {}), ("open_app", {"app_name": "chrome"})])
data = run_routine(rid).json()
FAIL_STATUS[0] = False
check("C22 a failed step is reported but later steps still run",
      data["status"] == "failed" and step_statuses(data) == ["failed", "completed"] and
      data["current_step"] == data["total_steps"] == 2 and
      counts() == Counter({"get_system_status": 1, "open_app": 1}),
      data)

# ============================================================
# Scenario D — AI tools (list_routines / run_routine) and the chat handoff
# ============================================================
reset()
with Session() as db:
    seed_builtins(db)
rid = make_routine("Chat Launcher", [("open_app", {"app_name": "chrome"}),
                                     ("get_system_status", {})])
fake = use_chat_ai(tool_reply(("list_routines", {})), text_reply("Here are your routines."))
r = ask("what routines do I have?")
data = r.json()
offered = [t["function"]["name"] for t in fake.requests[0]["tools"]]
tool_message = [m for m in fake.requests[1]["messages"] if m["role"] == "tool"][0]["content"]
with Session() as db:
    created = db.scalars(select(AgentWorkflow).where(AgentWorkflow.routine_id.isnot(None))).all()
check("D23 list_routines is an internal tool that reports every routine",
      r.status_code == 200 and {"list_routines", "run_routine", "open_app"} <= set(offered) and
      set(ROUTINE_REGISTRY) == {"list_routines", "run_routine"} and
      data["tool_runs"][0]["status"] == "success" and
      data["tool_runs"][0]["permission_level"] == "internal" and
      "Coding Mode" in tool_message and "Chat Launcher" in tool_message and
      CALLS == [] and created == [],
      (r.status_code, offered, tool_message, CALLS, created))

reset()
with Session() as db:
    seed_builtins(db)
rid = make_routine("Chat Launcher", [("open_app", {"app_name": "chrome"}),
                                     ("get_system_status", {})])
fake = use_chat_ai(tool_reply(("run_routine", {"routine": "Chat Launcher"})),
                   text_reply("Chat Launcher finished."))
r = ask("start Chat Launcher")
data = r.json()
run = data["tool_runs"][0]
exec_id = (run.get("data") or {}).get("execution_id")
with Session() as db:
    routine_state = json.loads(db.get(AgentWorkflow, exec_id).state_json)
check("D24 run_routine executes the stored steps and persists the run",
      r.status_code == 200 and data["status"] == "completed" and
      run["action"] == "run_routine" and run["status"] == "success" and
      run["data"]["routine_name"] == "Chat Launcher" and
      run["data"]["status"] == "completed" and
      CALLS == [("open_app", "chrome"), ("get_system_status", None)] and
      len(fake.requests) == 2 and
      routine_state["source"] == "routine" and routine_state["model_calls"] == 0,
      (r.status_code, data, CALLS, len(fake.requests)))

reset()
with Session() as db:
    seed_builtins(db)
rid = make_routine("Chat Secure", [("close_app", {"app_name": "notepad"}),
                                   ("get_system_status", {})])
fake = use_chat_ai(tool_reply(("run_routine", {"routine": "Chat Secure"})))
r = ask("start Chat Secure")
data = r.json()
run = data["tool_runs"][0]
cid = (data.get("pending_action") or {}).get("confirmation_id")
exec_id = (run.get("data") or {}).get("execution_id")
with Session() as db:
    pending_rows = db.scalars(select(AgentWorkflow).where(
        AgentWorkflow.pending_confirmation_id == cid)).all()
    chat_rows = db.scalars(select(AgentWorkflow).where(
        AgentWorkflow.routine_id.is_(None))).all()
handoff = (r.status_code == 200 and data["status"] == "requires_confirmation" and
           data["requires_confirmation"] is True and bool(cid) and
           data["pending_action"]["action"] == "close_app" and
           [s["status"] for s in data["plan"]] == ["waiting_confirmation", "pending"] and
           CALLS == [] and len(fake.requests) == 1 and
           len(pending_rows) == 1 and pending_rows[0].routine_id == rid and
           len(chat_rows) == 1 and chat_rows[0].status == "completed" and
           chat_rows[0].pending_confirmation_id is None)
r2 = confirm(cid, True)
resumed = execution(exec_id).json()
check("D25 a chat-started Level 2 routine hands its own approval back and resumes",
      handoff and r2.status_code == 200 and r2.json()["status"] == "executed" and
      resumed["status"] == "completed" and
      step_statuses(resumed) == ["completed", "completed"] and
      CALLS == [("close_app", "notepad"), ("get_system_status", None)],
      (r.status_code, data, CALLS, len(fake.requests), r2.text, resumed))

reset()
with Session() as db:
    seed_builtins(db)
rid = make_routine("Chat Launcher", [("open_app", {"app_name": "chrome"})])
fake = use_chat_ai(tool_reply(("run_routine", {"routine": "Make Coffee"})),
                   text_reply("I couldn't find that routine."))
r = ask("start Make Coffee")
data = r.json()
run = data["tool_runs"][0]
with Session() as db:
    created = db.scalars(select(AgentWorkflow).where(AgentWorkflow.routine_id.isnot(None))).all()
check("D26 an unknown routine fails safely and never invents steps",
      r.status_code == 200 and run["status"] == "failed" and
      "Coding Mode" in run["message"] and "Chat Launcher" in run["message"] and
      CALLS == [] and created == [] and data["pending_action"] is None,
      (r.status_code, run, CALLS, created))

reset()
with Session() as db:
    seed_builtins(db)
rid = make_routine("Chat Launcher", [("open_app", {"app_name": "chrome"})])
SERVICE[0] = build_service()
with Session() as db:
    by_id = run_routine_tool(db, "run_routine", {"routine": str(rid)}, SERVICE[0], "direct")
CALLS.clear()
with Session() as db:
    by_name = run_routine_tool(db, "run_routine", {"routine": "chat launcher"}, SERVICE[0], "direct")
nesting = [
    client.post("/api/routines", json={"name": "Nested 1", "steps": [
        {"action": "run_routine", "arguments": {"routine": "Chat Launcher"}}]}).status_code,
    client.post("/api/routines", json={"name": "Nested 2", "steps": [
        {"action": "list_routines", "arguments": {}}]}).status_code,
]
builder = {t["name"] for t in client.get("/api/routines/tools").json()}
check("D27 run_routine accepts an id or a case-insensitive name, and routines cannot nest",
      by_id["success"] and by_id["data"]["status"] == "completed" and
      by_name["success"] and by_name["data"]["status"] == "completed" and
      CALLS == [("open_app", "chrome")] and
      nesting == [422, 422] and {"list_routines", "run_routine"}.isdisjoint(builder),
      (by_id, by_name, CALLS, nesting, builder))

print("\nALL PASSED" if not failed else f"\n{failed} FAILED")
sys.exit(1 if failed else 0)
