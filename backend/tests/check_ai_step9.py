"""Offline test for Phase 5 Step 3: Secure LAN Mobile Remote Control.

No Groq/OpenAI call, no internet, no real app launch, no filesystem change.
Uses real SQLite tables, FastAPI routes, LangGraph workflow, 3-level permission
gate, and a mocked HTTP client for the model.

Scenarios:
    A  schema migration, LAN IP fallback, pairing PIN generation, expiry,
       single-use enforcement, and brute-force rate limit (429)
    B  hashed token storage (raw token never in DB), Bearer auth rejection on
       missing/invalid/expired/revoked tokens, last_seen_at update, local-host
       guard on desktop management endpoints (403)
    C  authenticated remote status, routine execution, chat, Level 2
       Approve/Cancel, Level 3 blocking, and observability source="remote"
    D  single-device revoke and Emergency Kill Switch (revoke-all)

Run from the backend folder:  python tests/check_ai_step9.py
"""
import hashlib
import json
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
from app.models.agent_message import AgentMessage
from app.models.agent_workflow import AgentWorkflow, AgentWorkflowStep
from app.models.automation_log import AutomationLog
from app.models.remote import RemotePairingCode, RemoteSession
from app.models.routine import Routine
from app.routes import agent_routes, observability as obs_routes, remote as remote_routes, routines as routine_routes
from app.services import remote_service as rs

# ---------- in-memory DB ----------
engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Base.metadata.create_all(engine)
ensure_workflow_schema(engine)
rs.ensure_schema(engine)
Session = sessionmaker(bind=engine)

failed = 0
passed = 0


def check(name, cond, extra=""):
    global failed, passed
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


# ---------- fake OpenAI transport ----------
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
api_app.include_router(remote_routes.router)
api_app.include_router(agent_routes.router)
api_app.include_router(routine_routes.router)
api_app.include_router(obs_routes.router)
api_app.dependency_overrides[get_db] = db_dep
api_app.dependency_overrides[agent_routes.get_agent_service] = lambda: SERVICE[0]
client = TestClient(api_app)
lan_client = TestClient(api_app, client=("192.168.1.42", 55000))


def reset():
    CALLS.clear()
    rs.reset_rate_limiter()
    with Session() as db:
        for model in (RemotePairingCode, RemoteSession, AgentWorkflowStep, AgentWorkflow,
                      AgentMessage, Routine, AutomationLog):
            db.query(model).delete()
        db.commit()


def build(*replies):
    fake = FakeOpenAI(replies)
    settings = AISettings(openai_api_key="sk-test", openai_model="test-model", openai_max_retries=0)
    ai = OpenAIService(settings, http_client=httpx.Client(transport=httpx.MockTransport(fake)))
    SERVICE[0] = ag.AgentService(ai, registry=REGISTRY, store=ag.PendingStore())
    return fake


def pair_device(name="Test Phone", ip_client=client):
    r_start = client.post("/api/remote/pair/start")
    assert r_start.status_code == 200, r_start.text
    code = r_start.json()["code"]
    r_verify = ip_client.post("/api/remote/pair/verify", json={"code": code, "device_name": name})
    assert r_verify.status_code == 200, r_verify.text
    return r_verify.json()


def auth_header(token):
    return {"Authorization": f"Bearer {token}"}


def make_routine(name, steps):
    payload = {"name": name, "steps": [{"action": action, "arguments": args} for action, args in steps]}
    r = client.post("/api/routines", json=payload)
    assert r.status_code == 201, r.text
    return r.json()["id"]


# ==================== SCENARIO A: Schema, PIN, Expiry, Single-use, Rate Limit ====================
print("\n--- Scenario A: Pairing & Brute-Force Protection ---")
reset()
build()

# Non-destructive ensure_schema idempotent check
rs.ensure_schema(engine)
tables = set(inspect(engine).get_table_names())
check("A1 remote SQLite tables exist",
      {"remote_pairing_codes", "remote_sessions"} <= tables)

# LAN URL info endpoint
r_info = client.get("/api/remote/info")
check("A2 /api/remote/info returns LAN URL and zero active sessions",
      r_info.status_code == 200 and r_info.json()["mobile_url"].endswith(":5173/mobile") and
      r_info.json()["active_sessions"] == 0, str(r_info.text))

# Start pairing generates 6-digit PIN and stores only SHA-256 hash
r_pin = client.post("/api/remote/pair/start")
pin_data = r_pin.json()
raw_pin = pin_data["code"]
with Session() as db:
    stored_pin = db.scalar(select(RemotePairingCode))
expected_pin_hash = hashlib.sha256(raw_pin.encode("utf-8")).hexdigest()
check("A3 pairing PIN is 6 digits and only SHA-256 hash is stored",
      r_pin.status_code == 200 and len(raw_pin) == 6 and raw_pin.isdigit() and
      pin_data["expires_in_seconds"] == 300 and
      stored_pin is not None and stored_pin.code_hash == expected_pin_hash and
      raw_pin not in stored_pin.code_hash)

# Valid pairing succeeds and consumes PIN (single-use)
r_ok = lan_client.post("/api/remote/pair/verify", json={"code": raw_pin, "device_name": "Pixel 9"})
check("A4 valid PIN pairs device and returns Bearer token",
      r_ok.status_code == 200 and len(r_ok.json()["token"]) >= 20 and
      r_ok.json()["device_name"] == "Pixel 9")

r_reuse = lan_client.post("/api/remote/pair/verify", json={"code": raw_pin, "device_name": "Clone"})
check("A5 reused pairing PIN is rejected (single-use enforcement)",
      r_reuse.status_code == 401)

# Expired PIN is rejected
r_exp_pin = client.post("/api/remote/pair/start")
exp_code = r_exp_pin.json()["code"]
with Session() as db:
    row = db.scalar(select(RemotePairingCode).order_by(RemotePairingCode.id.desc()))
    row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=10)
    db.commit()
r_exp = lan_client.post("/api/remote/pair/verify", json={"code": exp_code, "device_name": "Late Phone"})
check("A6 expired pairing PIN is rejected", r_exp.status_code == 401)

# Starting a new PIN invalidates older unused PINs
old_code = client.post("/api/remote/pair/start").json()["code"]
new_code = client.post("/api/remote/pair/start").json()["code"]
r_old = client.post("/api/remote/pair/verify", json={"code": old_code, "device_name": "Old"})
check("A7 older unused PIN is invalidated when a new PIN is generated",
      old_code != new_code and r_old.status_code == 401)

# Brute-force rate limiter: 5 failed attempts -> 6th returns 429
reset()
_ = client.post("/api/remote/pair/start").json()["code"]
brute_client = TestClient(api_app, client=("192.168.1.99", 55001))
statuses = [
    brute_client.post("/api/remote/pair/verify", json={"code": "000001", "device_name": "Bot"}).status_code
    for _ in range(5)
]
r_6th = brute_client.post("/api/remote/pair/verify", json={"code": "000001", "device_name": "Bot"})
check("A8 brute-force rate limit returns 429 after 5 failed attempts",
      all(s == 401 for s in statuses) and r_6th.status_code == 429, f"{statuses} -> {r_6th.status_code}")

# Different IP is unaffected by brute_client's lockout
other_client = TestClient(api_app, client=("192.168.1.50", 55002))
r_other_pair = pair_device("Allowed Phone", ip_client=other_client)
check("A9 rate limit is scoped per IP address",
      bool(r_other_pair["token"]))


# ==================== SCENARIO B: Hashed Tokens, Bearer Auth, Local-Host Guard ====================
print("\n--- Scenario B: Hashed Tokens, Bearer Auth & Local-Host Guard ---")
reset()
build()

paired = pair_device("Sharuk iPhone", ip_client=lan_client)
raw_token = paired["token"]
session_id = paired["session_id"]
expected_token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

with Session() as db:
    sess = db.get(RemoteSession, session_id)
    raw_not_stored = (sess is not None and sess.token_hash == expected_token_hash and
                      raw_token not in sess.token_hash)
    old_last_seen = sess.last_seen_at
check("B1 raw Bearer token is never stored in DB (SHA-256 hash only)", raw_not_stored)

# Missing / malformed / invalid token -> 401
r_no_auth = lan_client.get("/api/remote/status")
r_bad_scheme = lan_client.get("/api/remote/status", headers={"Authorization": f"Basic {raw_token}"})
r_bad_tok = lan_client.get("/api/remote/status", headers=auth_header("totally-invalid-token"))
check("B2 missing, malformed, and invalid Bearer tokens are rejected with 401",
      r_no_auth.status_code == 401 and r_bad_scheme.status_code == 401 and r_bad_tok.status_code == 401)

# Expired token -> 401
expired_pair = pair_device("Expired Phone", ip_client=lan_client)
with Session() as db:
    erow = db.get(RemoteSession, expired_pair["session_id"])
    erow.expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
    db.commit()
r_exp_tok = lan_client.get("/api/remote/status", headers=auth_header(expired_pair["token"]))
check("B3 expired Bearer token is rejected with 401", r_exp_tok.status_code == 401)

# Valid Bearer token succeeds and updates last_seen_at
r_status_ok = lan_client.get("/api/remote/status", headers=auth_header(raw_token))
with Session() as db:
    sess_after = db.get(RemoteSession, session_id)
check("B4 valid Bearer token accesses status and updates last_seen_at",
      r_status_ok.status_code == 200 and sess_after.last_seen_at >= old_last_seen)

# Non-loopback LAN client cannot access desktop management endpoints
r_lan_info = lan_client.get("/api/remote/info")
r_lan_start = lan_client.post("/api/remote/pair/start")
r_lan_list = lan_client.get("/api/remote/sessions")
r_lan_del = lan_client.delete(f"/api/remote/sessions/{session_id}")
r_lan_kill = lan_client.post("/api/remote/sessions/revoke-all")
check("B5 desktop management endpoints block non-loopback LAN clients (403)",
      all(r.status_code == 403 for r in (r_lan_info, r_lan_start, r_lan_list, r_lan_del, r_lan_kill)))


# ==================== SCENARIO C: Status, Routines, Chat & Level 2/3 Safety ====================
print("\n--- Scenario C: Authenticated Mobile Control & Safety Gate ---")
reset()
fake = build()
mobile = pair_device("Main Phone", ip_client=lan_client)
hdr = auth_header(mobile["token"])

r1_id = make_routine("Morning Check", [("get_system_status", {})])
r2_id = make_routine("Close Chrome", [("close_app", {"app_name": "chrome"})])

# C1: status returns metrics + routines
r_st = lan_client.get("/api/remote/status", headers=hdr)
st_json = r_st.json()
check("C1 remote status returns CPU/RAM/disk metrics and Smart Routines",
      r_st.status_code == 200 and
      {"cpu_percent", "memory_percent", "disk_percent", "routines", "device_name"} <= st_json.keys() and
      len(st_json["routines"]) == 2 and st_json["device_name"] == "Main Phone")

# C2: Level 1 routine executes through workflow graph and records source=remote
r_run1 = lan_client.post(f"/api/remote/routines/{r1_id}/run", headers=hdr)
obs_remote_routines = client.get("/api/observability/executions?source=remote").json()
check("C2 remote Level 1 routine executes and records source=remote in observability",
      r_run1.status_code == 200 and r_run1.json()["status"] == "completed" and
      ("get_system_status", None) in CALLS and
      any(e["execution_id"] == r_run1.json()["execution_id"] and e["source"] == "remote"
          for e in obs_remote_routines), str(obs_remote_routines))

# C2b: Level 2 routine pauses for approval instead of auto-running
CALLS.clear()
r_run2 = lan_client.post(f"/api/remote/routines/{r2_id}/run", headers=hdr)
check("C2b remote Level 2 routine pauses for explicit approval",
      r_run2.status_code == 200 and r_run2.json()["status"] == "waiting_for_approval" and
      r_run2.json()["pending_action"] is not None and not CALLS, r_run2.text)

# C3: remote chat Level 1 tool + reply + source=remote
CALLS.clear()
fake.replies = [tool_reply(("get_system_status", {})), text_reply("CPU is 12% and RAM is 41%.")]
r_chat1 = lan_client.post("/api/remote/chat", headers=hdr, json={"message": "Check system status"})
obs_all_remote = client.get("/api/observability/executions?source=remote").json()
check("C3 remote chat executes Level 1 tool, replies, and tags source=remote",
      r_chat1.status_code == 200 and r_chat1.json()["status"] == "completed" and
      r_chat1.json()["source"] == "remote" and ("get_system_status", None) in CALLS and
      len(obs_all_remote) >= 3)

# C4: remote chat Level 2 pauses -> Approve executes once
CALLS.clear()
fake.replies = [tool_reply(("close_app", {"app_name": "chrome"})), text_reply("Closed chrome.")]
r_chat2 = lan_client.post("/api/remote/chat", headers=hdr, json={"message": "Close chrome"})
cid_approve = (r_chat2.json().get("pending_action") or {}).get("confirmation_id")
r_app = lan_client.post("/api/remote/confirm", headers=hdr,
                        json={"confirmation_id": cid_approve, "confirmed": True})
check("C4 remote Level 2 approval pauses first, then executes on Approve",
      r_chat2.status_code == 200 and r_chat2.json()["requires_confirmation"] is True and
      r_app.status_code == 200 and r_app.json()["status"] == "executed" and
      CALLS == [("close_app", "chrome")], f"chat2={r_chat2.text} app={r_app.text}")

# C5: remote chat Level 2 pauses -> Cancel does NOT execute
CALLS.clear()
fake.replies = [tool_reply(("close_app", {"app_name": "notepad"})), text_reply("Cancelled.")]
r_chat3 = lan_client.post("/api/remote/chat", headers=hdr, json={"message": "Close notepad"})
cid_cancel = (r_chat3.json().get("pending_action") or {}).get("confirmation_id")
r_can = lan_client.post("/api/remote/confirm", headers=hdr,
                        json={"confirmation_id": cid_cancel, "confirmed": False})
check("C5 remote Level 2 cancel rejects without running the tool",
      r_chat3.json()["requires_confirmation"] is True and
      r_can.status_code == 200 and r_can.json()["status"] == "rejected" and not CALLS)

# C6: remote chat Level 3 is blocked (never executes, never offers approval)
CALLS.clear()
fake.replies = [tool_reply(("restricted_tool", {"path": "C:/Windows/System32"}))]
r_chat4 = lan_client.post("/api/remote/chat", headers=hdr, json={"message": "Run restricted tool"})
check("C6 Level 3 action remains strictly blocked from mobile",
      r_chat4.status_code == 200 and r_chat4.json()["status"] == "blocked" and
      r_chat4.json()["requires_confirmation"] is False and not CALLS, r_chat4.text)


# ==================== SCENARIO D: Single Revoke & Kill Switch ====================
print("\n--- Scenario D: Single Revoke & Emergency Kill Switch ---")
reset()
build()

d1 = pair_device("Phone One", ip_client=lan_client)
d2 = pair_device("Tablet Two", ip_client=lan_client)
d3 = pair_device("Phone Three", ip_client=lan_client)

r_list = client.get("/api/remote/sessions")
check("D1 desktop lists all 3 active paired sessions",
      r_list.status_code == 200 and sum(1 for s in r_list.json() if s["is_active"]) == 3)

# Single-device revoke
r_rev1 = client.delete(f"/api/remote/sessions/{d1['session_id']}")
r_d1_after = lan_client.get("/api/remote/status", headers=auth_header(d1["token"]))
r_d2_after = lan_client.get("/api/remote/status", headers=auth_header(d2["token"]))
check("D2 single revoke blocks revoked device immediately while keeping others active",
      r_rev1.status_code == 204 and r_d1_after.status_code == 401 and r_d2_after.status_code == 200)

# Kill switch revokes all remaining active sessions
r_kill = client.post("/api/remote/sessions/revoke-all")
r_d2_killed = lan_client.get("/api/remote/status", headers=auth_header(d2["token"]))
r_d3_killed = lan_client.get("/api/remote/status", headers=auth_header(d3["token"]))
r_info_after = client.get("/api/remote/info")
check("D3 Kill Switch revokes all remaining active sessions immediately",
      r_kill.status_code == 200 and r_kill.json()["revoked_count"] == 2 and
      r_d2_killed.status_code == 401 and r_d3_killed.status_code == 401 and
      r_info_after.json()["active_sessions"] == 0)

# Revoking missing session returns 404
r_missing = client.delete("/api/remote/sessions/999999")
check("D4 revoking unknown session returns 404", r_missing.status_code == 404)

print(f"\nTOTAL: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
