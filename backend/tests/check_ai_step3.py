"""Offline test for Step 3 (conversation memory). Fake OpenAI, fake tools, in-memory SQLite.
Run from the backend folder:  python tests/check_ai_step3.py
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models  # noqa: F401  (Phase 1 tables)
from app.ai import agent_service as ag
from app.ai import conversation_store as cs
from app.ai.ai_settings import AISettings
from app.ai.openai_service import OpenAIService
from app.automation import executor as ex
from app.database import Base, get_db
from app.models.agent_message import AgentMessage
from app.models.automation_log import AutomationLog
from app.routes import agent_routes
from app.routes import chat as phase1_chat

CALLS = []


def open_app(app_name: str):
    CALLS.append(("open_app", app_name))
    return {"success": True, "message": f"Opened {app_name}"}


def close_app(app_name: str):
    CALLS.append(("close_app", app_name))
    return {"success": True, "message": f"Closed {app_name}"}


REGISTRY = {"open_app": open_app, "close_app": close_app}


def fake_permission(action, confirmed=False):
    if action == "close_app":
        return {"level": "LEVEL_2", "allowed": confirmed, "requires_confirmation": not confirmed, "message": "Confirm"}
    return {"level": "LEVEL_1", "allowed": True, "requires_confirmation": False, "message": "ok"}


ex.check_permission = fake_permission
ex.get_tool = lambda name: REGISTRY[name]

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
        db.query(AgentMessage).delete()
        db.query(AutomationLog).delete()
        db.commit()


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


def build(*replies, fresh_db=True):
    """Builds a brand-new app + agent service (like a backend restart) on the SAME database."""
    if fresh_db:
        reset()
    fake = FakeOpenAI(replies)
    settings = AISettings(openai_api_key="sk-test", openai_model="test-model", openai_max_retries=0)
    ai = OpenAIService(settings, http_client=httpx.Client(transport=httpx.MockTransport(fake)))
    svc = ag.AgentService(ai, registry=REGISTRY)
    app = FastAPI()
    app.include_router(agent_routes.router)
    app.include_router(phase1_chat.router)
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


def hist(c, conv="default"):
    return c.get("/api/ai/agent/history", params={"conversation_id": conv}).json()


# 1. history saved with tool metadata
c, f = build(tools(("open_app", {"app_name": "chrome"})), text("Chrome is open."))
ask(c, "Open Chrome")
h = hist(c)
check("1 history saved: user + assistant", [m["role"] for m in h] == ["user", "assistant"] and h[1]["content"] == "Chrome is open.", h)
check("1 tool metadata saved (no bulky data)", h[1]["tool_runs"][0]["action"] == "open_app" and h[1]["tool_runs"][0]["data"] is None, h)

# 2. context passing: "Now close it"
c, f = build(tools(("open_app", {"app_name": "chrome"})), text("Chrome is open."),
             tools(("close_app", {"app_name": "chrome"})))
ask(c, "Open Chrome")
r = ask(c, "Now close it").json()
second = f.requests[2]["messages"]  # request 1,2 = first turn; request 3 = second turn
roles = [m["role"] for m in second]
check("2 second turn sends system + previous turn + new message", roles == ["system", "user", "assistant", "user"], roles)
check("2 previous tool use is visible to the model", "open_app(app_name=chrome)" in second[2]["content"], second[2])
check("2 follow-up resolved to the right app and asks approval",
      r["requires_confirmation"] and r["pending_action"]["arguments"] == {"app_name": "chrome"}, r)

# 3. history window
c, f = build(text("ok"))
with Session() as db:
    store = cs.ConversationStore(db)
    for i in range(30):
        store.add("default", "user", f"q{i}")
        store.add("default", "assistant", f"a{i}")
ask(c, "latest")
msgs = f.requests[0]["messages"]
check("3 only a controlled window is sent", len(msgs) <= 1 + cs.MAX_HISTORY_MESSAGES + 1 and msgs[-1]["content"] == "latest"
      and msgs[1]["role"] == "user", len(msgs))

# 4. conversations do not mix
c, f = build(text("A reply"), text("B reply"))
ask(c, "message in A", "chat-a")
ask(c, "message in B", "chat-b")
check("4 separate conversations", [m["content"] for m in hist(c, "chat-a")] == ["message in A", "A reply"]
      and len(f.requests[1]["messages"]) == 2, f.requests[1]["messages"])

# 5. restart persistence
c, f = build(text("Hello again"), fresh_db=False)  # new service + app, same DB
ask(c, "after restart", "chat-a")
check("5 after 'restart' old messages still used as context",
      any(m["content"] == "message in A" for m in f.requests[0]["messages"]) and len(hist(c, "chat-a")) == 4)

# 6. approval card persisted and resolved
c, f = build(tools(("close_app", {"app_name": "chrome"})))
ask(c, "close chrome")
h = hist(c)
cid = h[1]["pending_action"]["confirmation_id"]
check("6 pending approval saved with state waiting", h[1]["pending_state"] == "waiting" and not CALLS, h)
r = c.post("/api/ai/agent/confirm", json={"confirmation_id": cid, "confirmed": True}).json()
h = hist(c)
check("6 approve runs action, card resolved, result saved",
      r["status"] == "executed" and CALLS == [("close_app", "chrome")] and h[1]["pending_state"] == "approved"
      and h[-1]["role"] == "assistant" and h[-1]["tool_runs"][0]["status"] == "success", h)
check("6 approval cannot be reused", c.post("/api/ai/agent/confirm", json={"confirmation_id": cid, "confirmed": True}).status_code == 404
      and len(CALLS) == 1)

# 7. reject
c, f = build(tools(("close_app", {"app_name": "chrome"})))
ask(c, "close chrome")
cid = hist(c)[1]["pending_action"]["confirmation_id"]
c.post("/api/ai/agent/confirm", json={"confirmation_id": cid, "confirmed": False})
h = hist(c)
check("7 cancel saved, nothing ran", h[1]["pending_state"] == "rejected" and not CALLS and "cancelled" in h[-1]["content"].lower(), h)

# 8. approval survives restart (Phase 4 Step 2)
c, f = build(tools(("close_app", {"app_name": "chrome"})))
ask(c, "close chrome")
cid = hist(c)[1]["pending_action"]["confirmation_id"]
c2, _ = build(fresh_db=False)  # restart: the durable workflow row is reloaded
h = hist(c2)
check("8 after restart the old approval is still waiting and usable",
      h[1]["pending_state"] == "waiting", h)
r = c2.post("/api/ai/agent/confirm", json={"confirmation_id": cid, "confirmed": True})
check("8 approve after restart runs it exactly once",
      r.status_code == 200 and r.json()["status"] == "executed" and CALLS == [("close_app", "chrome")],
      (r.status_code, CALLS))

# 9. clear
c, f = build(tools(("close_app", {"app_name": "chrome"})))
ask(c, "close chrome")
cid = hist(c)[1]["pending_action"]["confirmation_id"]
r = c.delete("/api/ai/agent/history").json()
check("9 clear deletes the conversation", r["deleted"] == 2 and hist(c) == [], r)
check("9 approval of a cleared chat is dead", c.post("/api/ai/agent/confirm", json={"confirmation_id": cid, "confirmed": True}).status_code == 404 and not CALLS)

# 10. failed OpenAI call saves nothing
c, f = build(httpx.Response(429, json={"error": {"message": "x"}}))
check("10 OpenAI error: returns 429 and saves nothing", ask(c, "hi").status_code == 429 and hist(c) == [])

# 11. validation
c, f = build()
check("11 bad conversation_id rejected (422)", ask(c, "hi", "bad id!").status_code == 422)

# 12. Phase 1 chat untouched
c, f = build(text("agent reply"))
before = c.get("/api/chat/history").json()
ask(c, "hello agent")
r = c.post("/api/chat", json={"message": "hello phase 1"})
with Session() as db:
    n_agent = db.scalar(select(func.count(AgentMessage.id)))
check("12 Phase 1 /api/chat still works and is separate",
      r.status_code == 200 and n_agent == 2 and all(m["content"] != "hello agent" for m in c.get("/api/chat/history").json()))

print("\nALL PASSED" if not failed else f"\n{failed} FAILED")
sys.exit(1 if failed else 0)
