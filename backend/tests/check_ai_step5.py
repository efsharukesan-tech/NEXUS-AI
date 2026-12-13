"""Offline test for Phase 4 Step 2: LangGraph stateful workflow with pause + auto-resume.

No Groq call, no internet, no real Chrome/Notepad, no filesystem change.
Every tool is a deterministic in-memory mock; the real HTTP routes, SQLAlchemy
models, permission hook and workflow store are exercised.

Run from the backend folder:  python tests/check_ai_step5.py
"""
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models  # noqa: F401  (registers every table, incl. agent_workflows)
from app.ai import agent_service as ag
from app.ai.ai_settings import AISettings
from app.ai.openai_service import OpenAIService
from app.automation import executor as ex
from app.database import Base, get_db
from app.models.agent_message import AgentMessage
from app.models.agent_workflow import AgentWorkflow, AgentWorkflowStep
from app.models.automation_log import AutomationLog
from app.models.user_memory import UserMemory
from app.routes import agent_routes

# ---------- deterministic fake tools ----------
CALLS = []


def open_app(app_name: str):
    CALLS.append(("open_app", app_name))
    return {"success": True, "message": f"Opened {app_name}"}


def close_app(app_name: str):
    CALLS.append(("close_app", app_name))
    return {"success": True, "message": f"Closed {app_name}"}


def move_file(source_folder: str, source_path: str, dest_folder: str):
    CALLS.append(("move_file", source_path))
    return {"success": True, "message": f"Moved {source_path} to {dest_folder}"}


def get_system_status():
    CALLS.append(("get_system_status", None))
    return {"success": True, "message": "CPU 12%, RAM 41%"}


def delete_file(path: str):
    CALLS.append(("delete_file", path))
    return {"success": True, "message": "deleted"}


REGISTRY = {f.__name__: f for f in (open_app, close_app, move_file, get_system_status, delete_file)}
LEVELS = {"close_app": 2, "move_file": 2, "delete_file": 3}


def fake_permission(action, confirmed=False):
    lvl = LEVELS.get(action, 1)
    if lvl == 1:
        return {"level": "LEVEL_1", "allowed": True, "requires_confirmation": False, "message": "ok"}
    if lvl == 2:
        return {"level": "LEVEL_2", "allowed": confirmed, "requires_confirmation": not confirmed,
                "message": "Confirmation required"}
    return {"level": "LEVEL_3", "allowed": False, "requires_confirmation": False, "message": "Restricted action"}


ex.check_permission = fake_permission
ex.get_tool = lambda name: REGISTRY[name]

# ---------- in-memory DB (same schemas as production) ----------
engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Base.metadata.create_all(engine)
Session = sessionmaker(bind=engine)


def db_dep():
    db = Session()
    try:
        yield db
    finally:
        db.close()


def reset():
    CALLS.clear()
    with Session() as db:
        for m in (AgentMessage, AutomationLog, UserMemory, AgentWorkflow, AgentWorkflowStep):
            db.query(m).delete()
        db.commit()


# ---------- fake Groq/OpenAI ----------
def completion(message, finish):
    return {"id": "c", "object": "chat.completion", "created": 1, "model": "m",
            "choices": [{"index": 0, "finish_reason": finish, "message": message}]}


def text(t):
    return httpx.Response(200, json=completion({"role": "assistant", "content": t}, "stop"))


def tools(*calls):
    tcs = [{"id": f"call_{i + 1}", "type": "function", "function": {"name": n, "arguments": json.dumps(a)}}
           for i, (n, a) in enumerate(calls)]
    return httpx.Response(200, json=completion({"role": "assistant", "content": None, "tool_calls": tcs}, "tool_calls"))


class FakeOpenAI:
    def __init__(self, replies):
        self.replies, self.requests = list(replies), []

    def __call__(self, request):
        self.requests.append(json.loads(request.content))
        return self.replies.pop(0) if self.replies else httpx.Response(500, json={"error": {"message": "none"}})


def build(*replies, clock=None, fresh_db=True):
    if fresh_db:
        reset()
    fake = FakeOpenAI(replies)
    settings = AISettings(openai_api_key="sk-test", openai_model="test-model", openai_max_retries=0)
    ai = OpenAIService(settings, http_client=httpx.Client(transport=httpx.MockTransport(fake)))
    store = ag.PendingStore(clock=clock) if clock else ag.PendingStore()
    svc = ag.AgentService(ai, registry=REGISTRY, store=store)
    app = FastAPI()
    app.include_router(agent_routes.router)
    app.dependency_overrides[agent_routes.get_agent_service] = lambda: svc
    app.dependency_overrides[get_db] = db_dep
    return TestClient(app), fake


failed = 0


def check(name, cond, extra=""):
    global failed
    failed += not cond
    print(f"{'PASS' if cond else 'FAIL'}  {name}" + (f"   [{extra}]" if (extra and not cond) else ""))


def ask(c, msg, conv="default"):
    return c.post("/api/ai/agent", json={"message": msg, "conversation_id": conv})


def confirm(c, cid, yes=True):
    return c.post("/api/ai/agent/confirm", json={"confirmation_id": cid, "confirmed": yes})


def hist(c):
    return c.get("/api/ai/agent/history").json()


def workflow_row():
    with Session() as db:
        return db.scalars(select(AgentWorkflow).order_by(AgentWorkflow.created_at.desc())).first()


def plan_statuses(payload):
    return [s["status"] for s in payload["plan"]]


def counts():
    return Counter(name for name, _ in CALLS)


# ============================================================
# Scenario A — pause and auto-resume
# ============================================================
c, f = build(
    tools(("open_app", {"app_name": "chrome"}), ("close_app", {"app_name": "notepad"}),
          ("get_system_status", {}), ("get_system_status", {})),
    text("All four steps are done."),
)
r = ask(c, "Open Chrome, close Notepad, check CPU and check RAM.").json()
cid = r["pending_action"]["confirmation_id"]

check("A1 initial response asks for approval", r["status"] == "requires_confirmation" and r["requires_confirmation"], r)
check("A2 full plan is returned by /agent (2 done/waiting + 2 pending)",
      plan_statuses(r) == ["completed", "waiting_confirmation", "pending", "pending"], r["plan"])
check("A3 only step 1 executed before approval", CALLS == [("open_app", "chrome")], CALLS)
check("A4 workflow persisted as awaiting_approval",
      workflow_row().status == "awaiting_approval" and workflow_row().pending_signature is not None)

r2 = confirm(c, cid, True).json()
check("A5 approve resumes and completes every step",
      r2["status"] == "executed" and plan_statuses(r2) == ["completed"] * 4, r2)
check("A6 each action ran exactly once, in order",
      CALLS == [("open_app", "chrome"), ("close_app", "notepad"),
                ("get_system_status", None), ("get_system_status", None)] and
      counts() == Counter({"open_app": 1, "close_app": 1, "get_system_status": 2}), CALLS)
check("A7 work finished, no extra approval left",
      r2["pending_action"] is None and r2["requires_confirmation"] is False and workflow_row().status == "completed", r2)
check("A8 history shows the completed plan on the original card",
      plan_statuses(hist(c)[1]) == ["completed"] * 4, hist(c)[1]["plan"])
with Session() as db:
    receipts = db.scalars(select(AgentWorkflowStep)).all()
check("A9 execution receipts recorded for 4 steps", len(receipts) == 4 and all(x.status == "success" for x in receipts),
      [(x.step_index, x.status) for x in receipts])

# ============================================================
# Scenario B — two approval pauses
# ============================================================
c, f = build(
    tools(("open_app", {"app_name": "chrome"}), ("close_app", {"app_name": "notepad"}),
          ("move_file", {"source_folder": "downloads", "source_path": "report.pdf", "dest_folder": "documents"}),
          ("get_system_status", {})),
    text("Notepad closed, PDF moved, CPU checked."),
)
r = ask(c, "open chrome, close notepad, move report.pdf to documents, check cpu").json()
cid1 = r["pending_action"]["confirmation_id"]
check("B1 pauses at the first Level 2 action", plan_statuses(r) == ["completed", "waiting_confirmation", "pending", "pending"], r["plan"])

r2 = confirm(c, cid1, True).json()
check("B2 first approval resumes then pauses again at the second Level 2",
      r2["status"] == "executed" and r2["requires_confirmation"] and
      r2["pending_action"] and r2["pending_action"]["action"] == "move_file" and
      plan_statuses(r2) == ["completed", "completed", "waiting_confirmation", "pending"], r2)
check("B3 first approval cannot be reused", confirm(c, cid1, True).status_code == 404)

r3 = confirm(c, r2["pending_action"]["confirmation_id"], True).json()
check("B4 second approval completes the original plan",
      r3["status"] == "executed" and plan_statuses(r3) == ["completed"] * 4 and not r3["requires_confirmation"], r3)
check("B5 both approvals executed their exact action once",
      counts() == Counter({"open_app": 1, "close_app": 1, "move_file": 1, "get_system_status": 1}), CALLS)

# ============================================================
# Scenario C — cancel handling
# ============================================================
c, f = build(
    tools(("open_app", {"app_name": "chrome"}), ("close_app", {"app_name": "notepad"}),
          ("get_system_status", {})),
    text("Cancelled Notepad, CPU check finished."),
)
r = ask(c, "open chrome, close notepad, check cpu").json()
r2 = confirm(c, r["pending_action"]["confirmation_id"], False).json()
check("C1 cancelled step is marked cancelled and never ran",
      plan_statuses(r2) == ["completed", "cancelled", "completed"] and ("close_app", "notepad") not in CALLS and
      counts()["get_system_status"] == 1, (CALLS, r2["plan"]))
check("C2 completed work is preserved and the response is honest",
      r2["status"] == "rejected" and r2["tool_run"] is None and r2["pending_action"] is None, r2)
check("C3 cancelled approval is one-time", confirm(c, r["pending_action"]["confirmation_id"], True).status_code == 404)

# ============================================================
# Scenario D — stale, expired and duplicate approvals
# ============================================================
clock = [0.0]
c, f = build(tools(("close_app", {"app_name": "notepad"})), clock=lambda: clock[0])
cid = ask(c, "close notepad").json()["pending_action"]["confirmation_id"]
clock[0] = 301.0
check("D1 expired approval is refused (410), nothing runs", confirm(c, cid, True).status_code == 410 and not CALLS)

c, f = build(tools(("close_app", {"app_name": "notepad"})), text("Closed once."), text("Closed once."))
cid = ask(c, "close notepad").json()["pending_action"]["confirmation_id"]
r = confirm(c, cid, True).json()
check("D2 first approval executes exactly once", r["status"] == "executed" and CALLS == [("close_app", "notepad")], CALLS)
check("D3 duplicate approval rejected (404), no second run", confirm(c, cid, True).status_code == 404 and len(CALLS) == 1)
check("D4 unknown approval rejected (404)", confirm(c, "x" * 20, True).status_code == 404)
check("D5 no approval token is left behind", workflow_row().pending_confirmation_id is None)

# ============================================================
# Scenario E — persistence across a backend restart
# ============================================================
c, f = build(
    tools(("open_app", {"app_name": "chrome"}), ("close_app", {"app_name": "notepad"}),
          ("get_system_status", {})),
    text("Picked up exactly where I left off."),
)
r = ask(c, "open chrome, close notepad, check cpu").json()
cid = r["pending_action"]["confirmation_id"]
check("E1 paused before restart", CALLS == [("open_app", "chrome")], CALLS)

c2, _ = build(text("Picked up after restart."), fresh_db=False)  # brand-new service + app, same DB
h = hist(c2)
check("E2 restart keeps the approval usable", h[1]["pending_state"] == "waiting" and
      plan_statuses(h[1]) == ["completed", "waiting_confirmation", "pending"], h[1]["plan"])
r2 = confirm(c2, cid, True).json()
check("E3 approval after restart resumes the original workflow",
      r2["status"] == "executed" and plan_statuses(r2) == ["completed"] * 3 and
      CALLS == [("open_app", "chrome"), ("close_app", "notepad"), ("get_system_status", None)], (r2, CALLS))

# ============================================================
# Scenario F — Level 3 block
# ============================================================
c, f = build(tools(("open_app", {"app_name": "chrome"}), ("delete_file", {"path": "C:/x.txt"}),
                   ("get_system_status", {})))
r = ask(c, "open chrome, delete x.txt, check cpu").json()
check("F1 Level 3 is blocked, never executed", r["status"] == "blocked" and ("delete_file", "C:/x.txt") not in CALLS, r)
check("F2 remaining step is not executed after a block",
      CALLS == [("open_app", "chrome")] and plan_statuses(r) == ["completed", "blocked", "skipped"], (CALLS, r["plan"]))
check("F3 no approval card is offered for a blocked action", r["pending_action"] is None)

# ============================================================
# Extra: both endpoints keep the existing response contract
# ============================================================
c, f = build(tools(("open_app", {"app_name": "chrome"}), ("close_app", {"app_name": "notepad"})), text("Done."))
r = ask(c, "open chrome then close notepad").json()
check("G1 /agent response keeps its legacy keys",
      {"status", "reply", "requires_confirmation", "pending_action", "tool_runs", "plan", "model"} <= set(r), r)
r2 = confirm(c, r["pending_action"]["confirmation_id"], True).json()
check("G2 /agent/confirm returns the full plan and legacy keys",
      {"status", "message", "tool_run", "plan"} <= set(r2) and len(r2["plan"]) == 2, r2)

print("\nALL PASSED" if not failed else f"\n{failed} FAILED")
sys.exit(1 if failed else 0)
