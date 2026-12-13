"""Offline test for Step 4 (long-term memory + plan display). Fake OpenAI, fake tools, in-memory SQLite.
Run from the backend folder:  python tests/check_ai_step4.py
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

from app import models  # noqa: F401
from app.ai import agent_service as ag
from app.ai import memory_store as ms
from app.ai.ai_settings import AISettings
from app.ai.openai_service import OpenAIService
from app.automation import executor as ex
from app.database import Base, get_db
from app.models.agent_message import AgentMessage
from app.models.automation_log import AutomationLog
from app.models.user_memory import UserMemory
from app.routes import agent_routes

CALLS = []


def open_app(app_name: str):
    CALLS.append(("open_app", app_name))
    return {"success": True, "message": f"Opened {app_name}"}


def close_app(app_name: str):
    CALLS.append(("close_app", app_name))
    return {"success": True, "message": f"Closed {app_name}"}


def delete_file(path: str):
    CALLS.append(("delete_file", path))
    return {"success": True, "message": "deleted"}


def crash():
    raise RuntimeError("boom")


REGISTRY = {f.__name__: f for f in (open_app, close_app, delete_file, crash)}
LEVELS = {"close_app": 2, "delete_file": 3}


def fake_permission(action, confirmed=False):
    lvl = LEVELS.get(action, 1)
    if lvl == 1:
        return {"level": "LEVEL_1", "allowed": True, "requires_confirmation": False, "message": "ok"}
    if lvl == 2:
        return {"level": "LEVEL_2", "allowed": confirmed, "requires_confirmation": not confirmed, "message": "Confirm"}
    return {"level": "LEVEL_3", "allowed": False, "requires_confirmation": False, "message": "Restricted action"}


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
        for m in (AgentMessage, AutomationLog, UserMemory):
            db.query(m).delete()
        db.commit()


def mem_rows():
    with Session() as db:
        return [(r.category, r.content) for r in db.scalars(select(UserMemory).order_by(UserMemory.id)).all()]


def logs():
    with Session() as db:
        return [(a, s) for a, s in db.execute(select(AutomationLog.action, AutomationLog.status)).all()]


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
    if fresh_db:
        reset()
    fake = FakeOpenAI(replies)
    settings = AISettings(openai_api_key="sk-test", openai_model="test-model", openai_max_retries=0)
    ai = OpenAIService(settings, http_client=httpx.Client(transport=httpx.MockTransport(fake)))
    svc = ag.AgentService(ai, registry=REGISTRY)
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


def hist(c):
    return c.get("/api/ai/agent/history").json()


def sysmsg(f, i):
    return f.requests[i]["messages"][0]["content"]


# ===== memory REST CRUD =====
c, f = build()
r = c.post("/api/ai/memories", json={"category": "preference", "content": "Favorite code editor is VS Code"})
mid = r.json().get("id")
check("1 create memory (201)", r.status_code == 201 and r.json()["category"] == "preference", r.text)
check("1 duplicate is not stored twice", c.post("/api/ai/memories", json={"category": "preference", "content": "favorite code editor is vs code"}).json()["id"] == mid and len(mem_rows()) == 1)
c.post("/api/ai/memories", json={"category": "project", "content": "Building NEXUS AI"})
check("1 list + category filter", len(c.get("/api/ai/memories").json()) == 2 and len(c.get("/api/ai/memories", params={"category": "project"}).json()) == 1)
check("1 delete (204) then 404", c.delete(f"/api/ai/memories/{mid}").status_code == 204 and c.delete(f"/api/ai/memories/{mid}").status_code == 404)
check("1 bad category / empty / too long rejected (422)",
      c.post("/api/ai/memories", json={"category": "banana", "content": "x"}).status_code == 422
      and c.post("/api/ai/memories", json={"content": "  "}).status_code == 422
      and c.post("/api/ai/memories", json={"content": "x" * 301}).status_code == 422)
secrets = ["my password is hunter2", "api key: gsk_abcdefghijklmnopqrstuvwx", "card 4111 1111 1111 1111", "OTP = 482913"]
check("1 secrets refused (422), nothing stored", all(c.post("/api/ai/memories", json={"content": s}).status_code == 422 for s in secrets) and len(mem_rows()) == 1, mem_rows())
check("1 normal ML text is NOT blocked", c.post("/api/ai/memories", json={"category": "note", "content": "Learning token classification and pin memory in PyTorch"}).status_code == 201)

# ===== AI memory tools =====
c, f = build(tools(("save_memory", {"content": "Favorite code editor is VS Code", "category": "preference"})),
             text("Okay, I will remember that."),
             text("Your favorite editor is VS Code."), text("Still VS Code."))
r = ask(c, "Remember that my favorite code editor is VS Code").json()
names = [t["function"]["name"] for t in f.requests[0]["tools"]]
check("2 memory tools offered next to Phase 2 tools", {"save_memory", "list_memories", "delete_memory", "open_app"} <= set(names), names)
check("2 AI saved the memory (Level 1, internal)",
      mem_rows() == [("preference", "Favorite code editor is VS Code")] and r["tool_runs"][0]["status"] == "success"
      and r["tool_runs"][0]["permission_level"] == "internal" and r["status"] == "completed", r)
check("2 memory tool did not touch the Phase 2 executor or its log", not CALLS and not logs(), logs())
ask(c, "which editor do I like?", "other-chat")
check("3 memory injected into the system prompt (even in a new chat)", "Favorite code editor is VS Code" in sysmsg(f, 2) and "Long-term memories" in sysmsg(f, 2))
c.delete("/api/ai/agent/history")
ask(c, "and now?")
check("3 memory survives Clear Chat", hist(c)[0]["content"] == "and now?" and "VS Code" in sysmsg(f, 3) and len(mem_rows()) == 1)

# secrets via tool
c, f = build(tools(("save_memory", {"content": "my password is hunter2"})), text("I cannot store that."))
r = ask(c, "remember my password is hunter2").json()
check("4 AI cannot store secrets", mem_rows() == [] and r["tool_runs"][0]["status"] == "failed" and "secret" in r["tool_runs"][0]["message"], r)

# invalid args
c, f = build(tools(("save_memory", {"content": "x", "category": "banana"})), text("Sorry."))
r = ask(c, "remember x").json()
check("5 invalid category rejected, nothing stored", mem_rows() == [] and r["tool_runs"][0]["status"] == "invalid_arguments", r)

# delete by id + list tool
c, f = build()
mid = c.post("/api/ai/memories", json={"category": "note", "content": "Exam on Friday"}).json()["id"]
c, f2 = build(tools(("list_memories", {})), text("You have one memory."), tools(("delete_memory", {"memory_id": mid})), text("Deleted."), text("ok"), fresh_db=False)
ask(c, "what do you remember?")
tool_msg = [m for m in f2.requests[1]["messages"] if m["role"] == "tool"][0]["content"]
check("6 list_memories returns the saved items to the model", "Exam on Friday" in tool_msg, tool_msg)
check("6 prompt shows the id so the AI can delete", f"[{mid}] (note) Exam on Friday" in sysmsg(f2, 0))
ask(c, "forget the exam note")
ask(c, "hello")
check("6 delete_memory by id works and prompt updates", mem_rows() == [] and "Exam on Friday" not in sysmsg(f2, 4))

# prompt cap
c, f = build(text("ok"))
with Session() as db:
    st = ms.MemoryStore(db)
    for i in range(100):
        st.add("note", f"memory number {i} " + "x" * 120)
ask(c, "hi")
block = sysmsg(f, 0).split("Long-term memories")[1]
check("7 memory in prompt is capped", len(block) <= ms.PROMPT_CHARS + 200 and block.count("\n[") <= ms.PROMPT_ITEMS, len(block))

# ===== plan =====
c, f = build(tools(("open_app", {"app_name": "chrome"})), tools(("open_app", {"app_name": "notepad"})), text("Both opened."))
r = ask(c, "open chrome and notepad").json()
check("8 two steps -> plan with numbered completed steps",
      [(s["step"], s["status"]) for s in r["plan"]] == [(1, "completed"), (2, "completed")] and "Opened chrome" in r["plan"][0]["summary"], r["plan"])
c, f = build(tools(("open_app", {"app_name": "chrome"})), text("Opened."))
check("8 single step -> no plan", ask(c, "open chrome").json()["plan"] == [])

c, f = build(tools(("open_app", {"app_name": "chrome"})), tools(("close_app", {"app_name": "notepad"})))
r = ask(c, "open chrome then close notepad").json()
cid = r["pending_action"]["confirmation_id"]
check("9 pause mid-plan: completed + waiting_confirmation", [s["status"] for s in r["plan"]] == ["completed", "waiting_confirmation"] and r["requires_confirmation"], r["plan"])
check("9 history returns the same plan", [s["status"] for s in hist(c)[1]["plan"]] == ["completed", "waiting_confirmation"])
r2 = c.post("/api/ai/agent/confirm", json={"confirmation_id": cid, "confirmed": True}).json()
check("9 confirm response has the updated plan", [s["status"] for s in r2["plan"]] == ["completed", "completed"] and r2["status"] == "executed", r2)
check("9 history plan updated after approval", [s["status"] for s in hist(c)[1]["plan"]] == ["completed", "completed"])

c, f = build(tools(("open_app", {"app_name": "chrome"})), tools(("close_app", {"app_name": "notepad"})))
cid = ask(c, "x").json()["pending_action"]["confirmation_id"]
r2 = c.post("/api/ai/agent/confirm", json={"confirmation_id": cid, "confirmed": False}).json()
check("10 cancel -> step cancelled, nothing closed", [s["status"] for s in r2["plan"]] == ["completed", "cancelled"] and CALLS == [("open_app", "chrome")], r2)

c, f = build(tools(("open_app", {"app_name": "chrome"})), tools(("close_app", {"app_name": "notepad"})))
ask(c, "x")
cid = hist(c)[1]["pending_action"]["confirmation_id"]
c2, _ = build(fresh_db=False)  # restart: durable workflow state is reloaded
check("11 after restart the waiting step is still pending",
      [s["status"] for s in hist(c2)[1]["plan"]] == ["completed", "waiting_confirmation"], hist(c2)[1]["plan"])
r2 = c2.post("/api/ai/agent/confirm", json={"confirmation_id": cid, "confirmed": True}).json()
check("11 approve after restart resumes the workflow",
      r2["status"] == "executed" and [s["status"] for s in r2["plan"]] == ["completed", "completed"]
      and CALLS == [("open_app", "chrome"), ("close_app", "notepad")], r2)

c, f = build(tools(("open_app", {"app_name": "chrome"})), tools(("delete_file", {"path": "C:/x"})))
r = ask(c, "open chrome and delete x").json()
check("12 blocked step in plan, delete never ran", [s["status"] for s in r["plan"]] == ["completed", "blocked"] and ("delete_file", "C:/x") not in CALLS, r["plan"])

c, f = build(tools(("open_app", {"app_name": "chrome"})), tools(("crash", {})), text("A step failed."))
r = ask(c, "x").json()
check("13 failed step in plan", [s["status"] for s in r["plan"]] == ["completed", "failed"], r["plan"])

c, f = build(tools(("save_memory", {"content": "Building NEXUS AI", "category": "project"})), tools(("open_app", {"app_name": "code"})), text("Done."))
r = ask(c, "remember I'm building NEXUS AI and open code").json()
check("14 memory step + laptop step in one plan", [s["action"] for s in r["plan"]] == ["save_memory", "open_app"] and mem_rows() == [("project", "Building NEXUS AI")], r["plan"])

print("\nALL PASSED" if not failed else f"\n{failed} FAILED")
sys.exit(1 if failed else 0)
