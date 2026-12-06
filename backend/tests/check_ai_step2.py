"""Offline test for the Step 2 agent. No API key, no credits, nothing real is opened.
OpenAI is replaced by a fake server; the tools are fake; the REAL Phase 2 executor and
the REAL automation_logs table are used, so logging is truly tested.
Run from the backend folder:  python tests/check_ai_step2.py
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.ai import agent_service as ag
from app.ai.ai_settings import AISettings
from app.ai.openai_service import OpenAIService
from app.ai.tool_schemas import ToolArgumentError, ToolCatalog
from app.automation import executor as ex
from app.database import Base, get_db
from app.models.automation_log import AutomationLog
from app.routes import agent_routes

# ---------- fake tools (nothing real runs) ----------
CALLS = []


def get_system_status():
    CALLS.append(("get_system_status", {}))
    return {"success": True, "message": "CPU 12%", "cpu_percent": 12}


def open_app(app_name: str):
    CALLS.append(("open_app", {"app_name": app_name}))
    return {"success": True, "message": f"Opened {app_name}"}


def close_app(app_name: str):
    CALLS.append(("close_app", {"app_name": app_name}))
    return {"success": True, "message": f"Closed {app_name}"}


def create_folder(folder: str, folder_name: str):
    CALLS.append(("create_folder", {"folder": folder, "folder_name": folder_name}))
    return {"success": True, "message": f"Created {folder_name}"}


def delete_file(path: str):
    CALLS.append(("delete_file", {"path": path}))
    return {"success": True, "message": "deleted"}


def crash():
    raise RuntimeError("boom")


REGISTRY = {f.__name__: f for f in (get_system_status, open_app, close_app, create_folder, delete_file, crash)}
LEVELS = {"close_app": 2, "delete_file": 3}


def fake_permission(action, confirmed=False):
    lvl = LEVELS.get(action, 1)
    if lvl == 1:
        return {"level": "LEVEL_1", "allowed": True, "requires_confirmation": False, "message": "ok"}
    if lvl == 2:
        return {"level": "LEVEL_2", "allowed": confirmed, "requires_confirmation": not confirmed,
                "message": "Confirmation required"}
    return {"level": "LEVEL_3", "allowed": False, "requires_confirmation": False, "message": "Restricted action"}


# Use the real executor, but with fake permissions and fake tools.
ex.check_permission = fake_permission
ex.get_tool = lambda name: REGISTRY[name]

# ---------- in-memory database with the real log table ----------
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
        db.query(AutomationLog).delete()
        db.commit()


def logs():
    with Session() as db:
        return [(a, s) for a, s in db.execute(select(AutomationLog.action, AutomationLog.status)).all()]


# ---------- fake OpenAI ----------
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
        return self.replies.pop(0) if self.replies else httpx.Response(500, json={"error": {"message": "no reply"}})


def harness(*replies, clock=None):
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


def ask(c, msg="do it"):
    return c.post("/api/ai/agent", json={"message": msg})


def confirm(c, cid, yes=True):
    return c.post("/api/ai/agent/confirm", json={"confirmation_id": cid, "confirmed": yes})


# 1. plain chat
c, f = harness(text("Hello! How can I help?"))
r = ask(c, "hi").json()
names = [t["function"]["name"] for t in f.requests[0].get("tools", [])]
check("1 plain chat: text returned, no tools run", r["status"] == "reply" and r["tool_runs"] == [] and not CALLS, r)
check("1 tools + system prompt sent to OpenAI", "open_app" in names and f.requests[0]["messages"][0]["role"] == "system")

# 2. Level 1 auto-execute
c, f = harness(tools(("get_system_status", {})), text("Your CPU is at 12%."))
r = ask(c, "check cpu usage").json()
tool_msgs = [m for m in f.requests[1]["messages"] if m["role"] == "tool"]
check("2 Level 1 runs immediately and returns final summary",
      r["status"] == "completed" and r["reply"] == "Your CPU is at 12%." and CALLS == [("get_system_status", {})], r)
check("2 tool result sent back to OpenAI", len(tool_msgs) == 1 and tool_msgs[0]["tool_call_id"] == "call_1")
check("2 metadata returned + logged in automation_logs",
      r["tool_runs"][0]["status"] == "success" and ("get_system_status", "success") in logs(), logs())

# 3. Level 2 confirmation flow
c, f = harness(tools(("close_app", {"app_name": "chrome"})))
r = ask(c, "close chrome").json()
pend = r.get("pending_action") or {}
check("3 Level 2 NOT executed, confirmation requested",
      r["requires_confirmation"] and pend.get("action") == "close_app" and pend.get("arguments") == {"app_name": "chrome"}
      and not CALLS and len(f.requests) == 1, r)
check("3 attempt logged as confirmation_required", ("close_app", "confirmation_required") in logs(), logs())
r2 = confirm(c, pend["confirmation_id"]).json()
check("3 confirm executes the exact stored action", r2["status"] == "executed" and CALLS == [("close_app", {"app_name": "chrome"})], r2)
check("3 execution logged as success", ("close_app", "success") in logs(), logs())
r3 = confirm(c, pend["confirmation_id"])
check("3 same approval cannot be reused (404, no second run)", r3.status_code == 404 and len(CALLS) == 1)

# 4. reject
c, f = harness(tools(("close_app", {"app_name": "chrome"})))
cid = ask(c).json()["pending_action"]["confirmation_id"]
r = confirm(c, cid, False).json()
check("4 reject: nothing runs, id is dead", r["status"] == "rejected" and not CALLS and confirm(c, cid).status_code == 404)

# 5. expiry
t = [0.0]
c, f = harness(tools(("close_app", {"app_name": "chrome"})), clock=lambda: t[0])
cid = ask(c).json()["pending_action"]["confirmation_id"]
t[0] = 301
check("5 expired approval refused (410), nothing runs", confirm(c, cid).status_code == 410 and not CALLS)

# 6. tampering
c, f = harness(tools(("close_app", {"app_name": "chrome"})))
cid = ask(c).json()["pending_action"]["confirmation_id"]
r = c.post("/api/ai/agent/confirm", json={"confirmation_id": cid, "confirmed": True, "arguments": {"app_name": "evil"}})
check("6 confirm request with extra fields rejected (422)", r.status_code == 422 and not CALLS)
check("6 unknown id -> 404", confirm(c, "x" * 20).status_code == 404)

# 7. Level 3 blocked
c, f = harness(tools(("delete_file", {"path": "C:/x.txt"})))
r = ask(c, "delete my file").json()
check("7 Level 3 blocked, never executed, no extra LLM call",
      r["status"] == "blocked" and not CALLS and len(f.requests) == 1 and "can't" in r["reply"].lower(), r)
check("7 blocked attempt logged", ("delete_file", "blocked") in logs(), logs())

# 8. hallucinated tool
c, f = harness(tools(("run_shell", {"cmd": "format c:"})))
r = ask(c).json()
check("8 tool not in registry refused", r["status"] == "blocked" and not CALLS and not logs(), r)

# 9. invalid arguments
c, f = harness(tools(("open_app", {"wrong": "x"})), text("Sorry, I could not do that."))
r = ask(c).json()
check("9 invalid args: tool not run, error fed back to model",
      not CALLS and r["tool_runs"][0]["status"] == "invalid_arguments" and r["status"] == "reply"
      and "Invalid arguments" in f.requests[1]["messages"][-1]["content"], r)

# 10. multi-step
c, f = harness(tools(("open_app", {"app_name": "chrome"})),
               tools(("create_folder", {"folder": "downloads", "folder_name": "Test"})),
               text("Done: Chrome opened and folder created."))
r = ask(c, "Chrome open panni Test folder create pannu").json()
check("10 multi-step runs in order", [x[0] for x in CALLS] == ["open_app", "create_folder"] and r["status"] == "completed"
      and len(r["tool_runs"]) == 2 and len(f.requests) == 3, r)

# 11. step limit
c, f = harness(*[tools(("get_system_status", {})) for _ in range(6)])
r = ask(c).json()
check("11 loop stops at MAX_STEPS", r["status"] == "error" and len(CALLS) == ag.MAX_STEPS and len(f.requests) == ag.MAX_STEPS, r)

# 12. safe call then Level 2 in one batch
c, f = harness(tools(("get_system_status", {}), ("close_app", {"app_name": "chrome"})))
r = ask(c).json()
check("12 batch: Level 1 ran, Level 2 waits", r["requires_confirmation"] and CALLS == [("get_system_status", {})], r)

# 13. tool crash
c, f = harness(tools(("crash", {})), text("That failed."))
r = ask(c).json()
check("13 tool exception handled and logged", r["tool_runs"][0]["status"] == "failed" and ("crash", "failed") in logs(), r)

# 14. OpenAI errors
c, f = harness(httpx.Response(429, json={"error": {"message": "x"}}))
check("14 OpenAI rate limit -> 429, nothing runs", ask(c).status_code == 429 and not CALLS)
c, f = harness()
check("14 empty message rejected (422)", c.post("/api/ai/agent", json={"message": "  "}).status_code == 422)

# 15. argument validation + schemas
cat = ToolCatalog(REGISTRY)
try:
    cat.validate("open_app", {"app_name": 123})
    bad = False
except ToolArgumentError:
    bad = True
spec = {s["function"]["name"]: s["function"] for s in cat.specs()}
check("15 schema: required + no extra args allowed",
      spec["open_app"]["parameters"].get("required") == ["app_name"] and spec["open_app"]["parameters"].get("additionalProperties") is False)
check("15 wrong argument type rejected", bad)

# 16. YOUR real Phase 2 registry (schemas only, nothing is executed)
from app.automation.registry import TOOL_REGISTRY

real = ToolCatalog(TOOL_REGISTRY)
check(f"16 real registry: {len(real.specs())} tools converted", len(real.specs()) == len(TOOL_REGISTRY))
print("\nYour real tools and their parameters (paste this if something looks wrong):")
for s in real.specs():
    p = s["function"]["parameters"]
    print(f"  {s['function']['name']}: {list(p.get('properties', {}))}  required={p.get('required', [])}")

print("\nALL PASSED" if not failed else f"\n{failed} FAILED")
sys.exit(1 if failed else 0)
