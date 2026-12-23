"""Offline test for Phase 7 Step 4: NEXUS MCP Server (Model Context Protocol).

Zero real network calls, zero Groq/LLM calls, zero real user folders touched, and
zero writes to the real `database/nexus.db`. All service/adapter tests use
in-memory SQLite (StaticPool); the stdio smoke test uses a TemporaryDirectory
database via `DATABASE_URL`.

Scenarios:
    A  additive schema initialization + existing-row preservation
    B  read-only tools (briefing, RAG search, captures, reminders, alerts, routines, previews)
    C  safe write tools (capture URL guards/RAG sync, reminder parsing, read-only organizer preview)
    D  run_safe_tool Level 1/2/3 + AutomationLog + Observability source='mcp'
    E  HTTP transport gate default OFF + Bearer 401/200 when explicitly enabled
    F  /api/mcp/info catalog + valid JSON snippets + no secret leaks
    G  official SDK stdio initialize / tools / resources / tool calls against temp DB

Run from the backend folder:  python tests/check_ai_step17.py
"""
import asyncio
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ["NEXUS_REMINDERS_ENABLED"] = "0"
os.environ["NEXUS_REMINDERS_TOAST"] = "0"
os.environ["NEXUS_WATCHDOG_ENABLED"] = "0"
os.environ["NEXUS_WATCHDOG_TOAST"] = "0"
os.environ["NEXUS_SCHEDULER_ENABLED"] = "0"
os.environ["NEXUS_TRIGGERS_ENABLED"] = "0"
os.environ["NEXUS_TRIGGERS_TOAST"] = "0"
os.environ["NEXUS_MCP_HTTP_ENABLED"] = "0"

BACKEND = Path(__file__).resolve().parents[1]
REAL_DB = BACKEND.parent / "database" / "nexus.db"
_real_db_stat_at_start = None
if REAL_DB.exists():
    _st = REAL_DB.stat()
    _real_db_stat_at_start = (_st.st_mtime_ns, _st.st_size)

sys.path.insert(0, str(BACKEND))

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models  # noqa: F401
from app.ai.workflow_store import ensure_schema as ensure_workflow_schema
from app.automation import registry as tool_registry
from app.database import Base, get_db
from app.models.agent_workflow import AgentWorkflow, AgentWorkflowStep
from app.models.alert import AlertEvent
from app.models.automation_log import AutomationLog
from app.models.capture import CaptureItem
from app.models.knowledge import KnowledgeChunk, KnowledgeDocument
from app.models.organizer import OrganizerMove, OrganizerRun
from app.models.reminder import Reminder
from app.models.remote import RemotePairingCode, RemoteSession
from app.models.routine import Routine
from app.models.task import Task
from app.mcp import client_configs, server as mcp_server
from app.mcp import tools_adapter as adapter
from app.routes import mcp as mcp_routes
from app.routes import observability as observability_routes
from app.schemas.reminder import ReminderCreate
from app.schemas.routine import RoutineCreate, RoutineStepIn
from app.services import (
    capture_service as cs,
    knowledge_service as ks,
    organizer_service,
    remote_service,
    reminder_service,
    routine_service,
    watchdog_service,
)

# ---------- isolated in-memory DB ----------
engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Base.metadata.create_all(engine)
ensure_workflow_schema(engine)
organizer_service.ensure_organizer_schema(engine)
reminder_service.ensure_reminders_schema(engine)
cs.ensure_capture_schema(engine)
ks.ensure_schema(engine)
remote_service.ensure_schema(engine)
Session = sessionmaker(bind=engine)
mcp_server.set_session_factory(Session)

passed = 0
failed = 0


def check(name, cond, extra=""):
    global passed, failed
    if cond:
        passed += 1
    else:
        failed += 1
    print(f"{'PASS' if cond else 'FAIL'}  {name}" + (f"   [{extra}]" if (extra and not cond) else ""))


def reset():
    with Session() as db:
        for table in reversed(Base.metadata.sorted_tables):
            db.execute(table.delete())
        db.commit()


def db_dep():
    db = Session()
    try:
        yield db
    finally:
        db.close()


def expect_raises(fn, exc_types):
    try:
        fn()
        return False
    except exc_types:
        return True


# ==================== Scenario A: Schema Initialization ====================
print("\n--- Scenario A: Additive Schema Initialization ---")
mig_engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
Task.__table__.create(mig_engine)
MigSession = sessionmaker(bind=mig_engine)
with MigSession() as mdb:
    keep = Task(title="Existing task before MCP schema init", completed=False)
    mdb.add(keep)
    mdb.commit()
    keep_id = keep.id

mcp_server.ensure_mcp_schema(mig_engine)
mcp_server.ensure_mcp_schema(mig_engine)  # idempotent
after = inspect(mig_engine)
table_names = set(after.get_table_names())
with MigSession() as mdb:
    kept = mdb.get(Task, keep_id)
    cap_count = len(mdb.query(CaptureItem).all())

check(
    "A1 ensure_mcp_schema additively creates MCP/service tables and is idempotent",
    {"agent_workflows", "agent_workflow_steps", "knowledge_documents", "capture_items",
     "reminders", "organizer_runs", "alert_events", "routines", "remote_sessions"} <= table_names,
    str(sorted(table_names)),
)
check(
    "A2 schema initialization preserves existing rows and seeds zero captures",
    kept is not None and kept.title == "Existing task before MCP schema init" and cap_count == 0,
)


# ==================== Scenario B: Read-Only Tools ====================
print("\n--- Scenario B: Read-Only Tools ---")
reset()
now = datetime.now(timezone.utc)
with Session() as db:
    db.add_all([
        Task(title="Pending MCP validation task", completed=False),
        Task(title="Completed task", completed=True),
    ])
    db.add_all([
        Reminder(title="Upcoming report", notes="Bring numbers", due_at=now + timedelta(hours=2),
                 repeat="none", status="pending", notified_desktop=False, created_at=now, updated_at=now),
        Reminder(title="Overdue item", notes=None, due_at=now - timedelta(minutes=5),
                 repeat="none", status="pending", notified_desktop=False, created_at=now, updated_at=now),
        Reminder(title="Finished item", notes=None, due_at=now - timedelta(days=1),
                 repeat="none", status="done", notified_desktop=False, created_at=now, updated_at=now),
    ])
    db.add_all([
        AlertEvent(rule_id=None, metric="cpu_percent", observed_value=95.0, threshold=90.0,
                   severity="critical", message="CPU usage high", notified_desktop=False,
                   acknowledged=False, created_at=now),
        AlertEvent(rule_id=None, metric="memory_percent", observed_value=91.0, threshold=90.0,
                   severity="warning", message="Memory accepted alert", notified_desktop=False,
                   acknowledged=True, acknowledged_at=now, created_at=now - timedelta(minutes=2)),
    ])
    db.commit()

    routine_service.create_routine(db, RoutineCreate(
        name="MCP Routine Summary",
        description="Two-step routine",
        steps=[
            RoutineStepIn(action="get_system_status", arguments={}),
            RoutineStepIn(action="create_folder", arguments={"folder": "documents", "folder_name": "MCP Routine Folder"}),
        ],
    ))

    ks.ingest_text(
        db,
        title="NEXUS MCP Handbook",
        text="The local MCP server exposes safe memory search and permission-gated tools. Citation guide marker: mcp-test-handbook.",
        source_path="uploaded_mcp_handbook.txt",
    )
    active_cap = cs.create_capture(db, content="Alpha note about #aurora and local memory", source="desktop")
    cs.create_capture(db, content="Beta idea about #beta", kind="idea", source="mobile")
    archived_cap = cs.create_capture(db, content="Archived capture about #aurora", source="desktop")
    cs.update_capture(db, archived_cap["id"], archived=True)
    active_id = active_cap["id"]

    with tempfile.TemporaryDirectory() as td1, tempfile.TemporaryDirectory() as td2:
        d1 = Path(td1)
        d2 = Path(td2)
        (d1 / "notes.txt").write_text("review me", encoding="utf-8")
        (d1 / "photo.png").write_bytes(b"pngdata")
        (d2 / "move-me.txt").write_text("apply me", encoding="utf-8")
        preview1 = organizer_service.create_preview_run(db, source_dir=str(d1))
        preview2 = organizer_service.create_preview_run(db, source_dir=str(d2))
        organizer_service.apply_preview_run(db, preview2.id)
        preview1_id = preview1.id

    # B snapshot / read tools
    brief = adapter.get_daily_briefing(db)
    brief_json_ok = bool(json.dumps(brief, ensure_ascii=False))
    brief_reminders_ok = all(
        isinstance(r, dict) and isinstance(r.get("due_at"), str)
        for r in (brief.get("overdue_reminders", []) + brief.get("today_reminders", []))
    )

    search_res = adapter.search_knowledge(db, "mcp-test-handbook", top_k=5)
    high_res = adapter.search_knowledge(db, "mcp-test-handbook", top_k=100)
    zero_res = adapter.search_knowledge(db, "mcp-test-handbook", top_k=0)
    first_hit = (search_res.get("results") or [{}])[0]

    caps_default = adapter.list_captures(db)
    caps_filtered = adapter.list_captures(db, q="aurora", kind="note", limit=10)
    caps_limited = adapter.list_captures(db, limit=1)

    rem_open = adapter.list_reminders(db)
    rem_all = adapter.list_reminders(db, include_done=True)

    original_snapshot = watchdog_service.read_metrics_snapshot
    watchdog_service.read_metrics_snapshot = lambda _db: {
        "cpu_percent": 12.3, "memory_percent": 45.6, "disk_percent": 60.0,
        "battery_percent": None, "battery_plugged": None,
    }
    try:
        alerts_open = adapter.get_system_alerts(db)
        alerts_all = adapter.get_system_alerts(db, unacknowledged_only=False)
    finally:
        watchdog_service.read_metrics_snapshot = original_snapshot

    routines = adapter.list_routines(db)
    previews = adapter.list_pending_organizer_previews(db)

    routine_row = (routines.get("routines") or [{}])[0]
    preview_ids = [p.get("id") for p in previews.get("previews", [])]

check("B1 get_daily_briefing returns JSON-safe task/schedule/reminder briefing",
      brief_json_ok and brief.get("pending_tasks_count") == 1 and brief_reminders_ok and
      brief.get("unacknowledged_alerts_count") == 1, str(brief)[:300])
check("B2 search_knowledge returns RAG title/snippet/citation and clamps top_k to 1-15",
      search_res.get("count", 0) >= 1 and
      first_hit.get("title") == "NEXUS MCP Handbook" and
      "mcp-test-handbook" in (first_hit.get("snippet") or "") and
      "NEXUS MCP Handbook" in (first_hit.get("citation") or "") and
      high_res.get("top_k") == 15 and zero_res.get("top_k") == 1,
      f"search={search_res} high={high_res.get('top_k')} zero={zero_res.get('top_k')}")
check("B3 list_captures returns active captures only, with q/kind/limit filters",
      caps_default.get("count") == 2 and
      all(item.get("archived") is False for item in caps_default.get("items", [])) and
      all(item.get("id") != archived_cap["id"] for item in caps_default.get("items", [])) and
      caps_filtered.get("count") == 1 and caps_filtered["items"][0]["id"] == active_id and
      caps_limited.get("count") == 1,
      f"default={caps_default.get('count')} filtered={caps_filtered}")
check("B4 list_reminders excludes done by default and includes due_count",
      rem_open.get("count") == 2 and rem_all.get("count") == 3 and
      rem_open.get("due_count", 0) >= 1 and
      all(r.get("status") != "done" for r in rem_open.get("reminders", [])) and
      any(r.get("status") == "done" for r in rem_all.get("reminders", [])),
      f"open={rem_open.get('count')} all={rem_all.get('count')} due={rem_open.get('due_count')}")
check("B5 get_system_alerts returns health snapshot and filters unacknowledged alerts",
      alerts_open.get("health", {}).get("cpu_percent") == 12.3 and
      alerts_open.get("count") == 1 and alerts_open.get("unacknowledged_count") == 1 and
      alerts_open["alerts"][0]["message"] == "CPU usage high" and
      alerts_all.get("count") == 2,
      f"open={alerts_open} all_count={alerts_all.get('count')}")
check("B6 list_routines returns step count and max permission level without step arguments",
      routines.get("count") == 1 and routine_row.get("step_count") == 2 and
      routine_row.get("max_permission_level") == "LEVEL_2_CONFIRMATION" and
      routine_row.get("max_permission_rank") == 2 and
      all("arguments" not in step for step in routine_row.get("steps", [])),
      str(routine_row))
check("B7 list_pending_organizer_previews returns preview status runs only",
      previews.get("count") == 1 and preview_ids == [preview1_id] and
      previews["previews"][0].get("status") == "preview",
      f"ids={preview_ids} previews={previews}")


# ==================== Scenario C: Safe Write Tools ====================
print("\n--- Scenario C: Safe Write Tools ---")
reset()
with Session() as db:
    note = adapter.create_capture(
        db,
        content="Offline MCP note about #offline-kb and #testing",
        title="",
        tags=["#MCP", "offline-kb"],
    )
    link = adapter.create_capture(db, content="https://example.org/mcp-guide")
    docs_after_capture = len(db.query(KnowledgeDocument).all())
    caps_after_capture = len(db.query(CaptureItem).all())
    rag_hits = adapter.search_knowledge(db, "offline-kb", top_k=5)

    unsafe_js = expect_raises(
        lambda: adapter.create_capture(db, content="javascript:alert(1)"),
        cs.CaptureError,
    )
    unsafe_file = expect_raises(
        lambda: adapter.create_capture(db, content="file:///C:/Windows/win.ini"),
        cs.CaptureError,
    )
    docs_after_unsafe = len(db.query(KnowledgeDocument).all())
    caps_after_unsafe = len(db.query(CaptureItem).all())

    rem = adapter.create_reminder(db, title="MCP check-in", due_at="+15m", repeat="daily", notes="from MCP")
    rem2 = adapter.create_reminder(db, title="Tomorrow standup", due_at="tomorrow 09:00", repeat="none", notes="")
    rem_count_after_valid = len(db.query(Reminder).all())
    bad_due = expect_raises(
        lambda: adapter.create_reminder(db, title="Bad due", due_at="not-a-time"),
        reminder_service.ReminderError,
    )
    bad_repeat = expect_raises(
        lambda: adapter.create_reminder(db, title="Bad repeat", due_at="+5m", repeat="yearly"),
        ValidationError,
    )
    rem_count_after_bad = len(db.query(Reminder).all())

    with tempfile.TemporaryDirectory() as td:
        folder = Path(td)
        (folder / "report.txt").write_text("hello", encoding="utf-8")
        (folder / "photo.png").write_bytes(b"img")
        before_entries = sorted(p.name for p in folder.iterdir())
        preview = adapter.create_organizer_preview(db, str(folder))
        after_entries = sorted(p.name for p in folder.iterdir())
        files_intact = (folder / "report.txt").is_file() and (folder / "photo.png").is_file()
        protected_blocked = expect_raises(
            lambda: adapter.create_organizer_preview(db, str(BACKEND)),
            organizer_service.OrganizerError,
        )
        status_preview = preview.get("status")

check("C1 create_capture stores source='mcp', extracts tags, auto-indexes RAG",
      note.get("source") == "mcp" and note.get("indexed") is True and
      note.get("knowledge_doc_id") is not None and
      {"offline-kb", "testing", "mcp"} <= set(note.get("tags", [])) and
      link.get("kind") == "link" and link.get("url") == "https://example.org/mcp-guide" and
      link.get("source") == "mcp" and docs_after_capture == 2 and caps_after_capture == 2 and
      any(h.get("title") == note.get("title") and h.get("citation") for h in rag_hits.get("results", [])),
      f"note={note} rag={rag_hits}")
check("C2 unsafe URL schemes are rejected before storage and RAG indexing",
      unsafe_js and unsafe_file and docs_after_unsafe == docs_after_capture and
      caps_after_unsafe == caps_after_capture,
      f"js={unsafe_js} file={unsafe_file}")
check("C3 create_reminder uses existing quick-time parser/repeat validation",
      rem.get("repeat") == "daily" and rem.get("status") == "pending" and
      rem.get("notes") == "from MCP" and rem.get("due_at", "").endswith("Z") and
      rem2.get("repeat") == "none" and rem_count_after_valid == 2 and
      bad_due and bad_repeat and rem_count_after_bad == 2,
      f"rem={rem} rem2={rem2} bad_due={bad_due} bad_repeat={bad_repeat}")
check("C4 create_organizer_preview is a read-only dry-run with protected-path guards",
      status_preview == "preview" and preview.get("planned_count") == 2 and
      len(preview.get("moves", [])) == 2 and
      all(m.get("status") == "planned" for m in preview.get("moves", [])) and
      before_entries == after_entries and files_intact and protected_blocked and
      len(db.query(OrganizerRun).filter(OrganizerRun.status == "preview").all()) == 1,
      f"preview={preview} before={before_entries} after={after_entries} protected={protected_blocked}")


# ==================== Scenario D: run_safe_tool + Observability ====================
print("\n--- Scenario D: run_safe_tool Permission Gate + Observability ---")
reset()
calls = []
orig_status_tool = tool_registry.TOOL_REGISTRY.get("get_system_status")
orig_create_folder = tool_registry.TOOL_REGISTRY.get("create_folder")
orig_delete_file = tool_registry.TOOL_REGISTRY.get("delete_file")


def fake_status():
    calls.append(("get_system_status", {}))
    return {"success": True, "message": "MCP fake status ok"}


def fake_create_folder(folder: str, folder_name: str, sub_path: str = ""):
    calls.append(("create_folder", {"folder": folder, "folder_name": folder_name, "sub_path": sub_path}))
    return {"success": True, "message": "should never run"}


def fake_delete_file(path: str):
    calls.append(("delete_file", {"path": path}))
    return {"success": True, "message": "should never run"}


tool_registry.TOOL_REGISTRY["get_system_status"] = fake_status
tool_registry.TOOL_REGISTRY["create_folder"] = fake_create_folder
tool_registry.TOOL_REGISTRY["delete_file"] = fake_delete_file
try:
    with Session() as db:
        res_l1 = adapter.run_safe_tool(db, "get_system_status", {})
        auto_l1 = db.query(AutomationLog).filter(AutomationLog.action == "get_system_status").all()
        wf_l1 = db.get(AgentWorkflow, res_l1.get("execution_id"))
        step_l1 = db.query(AgentWorkflowStep).filter(
            AgentWorkflowStep.execution_id == res_l1.get("execution_id")).first()
        calls_after_l1 = list(calls)

        res_bad_args = adapter.run_safe_tool(db, "get_system_status", {"bogus": 1})
        auto_after_bad = db.query(AutomationLog).count()

        res_l2 = adapter.run_safe_tool(
            db, "create_folder", {"folder": "desktop", "folder_name": "MCP_SHOULD_NOT_EXIST"}
        )
        auto_l2 = db.query(AutomationLog).filter(AutomationLog.action == "create_folder").all()
        wf_l2 = db.get(AgentWorkflow, res_l2.get("execution_id"))
        step_l2 = db.query(AgentWorkflowStep).filter(
            AgentWorkflowStep.execution_id == res_l2.get("execution_id")).first()

        res_l3 = adapter.run_safe_tool(db, "delete_file", {"path": "C:/temp/should-not-delete.txt"})
        calls_after_l3 = list(calls)
        auto_l3 = db.query(AutomationLog).filter(AutomationLog.action == "delete_file").all()
        wf_l3 = db.get(AgentWorkflow, res_l3.get("execution_id"))
        step_l3 = db.query(AgentWorkflowStep).filter(
            AgentWorkflowStep.execution_id == res_l3.get("execution_id")).first()

        res_shell = adapter.run_safe_tool(db, "run_shell", {"command": "echo hi"})
        res_unknown = adapter.run_safe_tool(db, "not_a_real_tool", {})
        calls_after_blocked = list(calls)

        def _trace_snapshot(wf, step):
            if wf is None:
                return None
            snap = {"source": wf.source, "status": wf.status, "error": wf.error_message}
            if step is not None:
                snap["step"] = {
                    "telemetry_status": step.telemetry_status,
                    "permission_level": step.permission_level,
                    "approval_required": bool(step.approval_required),
                }
            else:
                snap["step"] = None
            return snap

        auto_l1_status = auto_l1[0].status if auto_l1 else None
        trace_l1 = _trace_snapshot(wf_l1, step_l1)
        trace_l2 = _trace_snapshot(wf_l2, step_l2)
        trace_l3 = _trace_snapshot(wf_l3, step_l3)

        from app.services import observability_service as obs_svc
        mcp_execs = obs_svc.list_executions(db, source="mcp", limit=50)
        chat_execs = obs_svc.list_executions(db, source="chat", limit=50)
        tool_execs = obs_svc.list_executions(db, source="mcp", tool_name="get_system_status", limit=50)
        paused_execs = obs_svc.list_executions(db, source="mcp", status="paused_for_approval", limit=50)
        blocked_execs = obs_svc.list_executions(db, source="mcp", status="blocked", limit=50)
        summary = obs_svc.summary(db)
finally:
    if orig_status_tool is not None:
        tool_registry.TOOL_REGISTRY["get_system_status"] = orig_status_tool
    if orig_create_folder is not None:
        tool_registry.TOOL_REGISTRY["create_folder"] = orig_create_folder
    if orig_delete_file is None:
        tool_registry.TOOL_REGISTRY.pop("delete_file", None)
    else:
        tool_registry.TOOL_REGISTRY["delete_file"] = orig_delete_file

# Observability route with isolated app
obs_app = FastAPI()
obs_app.include_router(observability_routes.router)
obs_app.dependency_overrides[get_db] = db_dep
obs_client = TestClient(obs_app)
r_obs_mcp = obs_client.get("/api/observability/executions", params={"source": "mcp"})
r_obs_bad = obs_client.get("/api/observability/executions", params={"source": "mcp-bogus"})
obs_body = r_obs_mcp.json() if r_obs_mcp.status_code == 200 else []

check("D1 Level 1 executes once, logs AutomationLog, and writes Observability source='mcp' trace",
      res_l1.get("success") is True and res_l1.get("executed") is True and
      res_l1.get("status") == "success" and res_l1.get("source") == "mcp" and
      res_l1.get("permission_level") == "LEVEL_1_SAFE" and
      calls_after_l1 == [("get_system_status", {})] and len(auto_l1) == 1 and
      auto_l1_status == "success" and trace_l1 is not None and
      trace_l1["source"] == "mcp" and trace_l1["status"] == "completed" and
      trace_l1["step"] is not None and trace_l1["step"]["telemetry_status"] == "completed" and
      trace_l1["step"]["permission_level"] == 1,
      f"res={res_l1} calls={calls_after_l1} logs={len(auto_l1)} trace={trace_l1}")

check("D2 Level 1 invalid arguments are rejected before execution",
      res_bad_args.get("status") == "invalid_arguments" and
      res_bad_args.get("executed") is False and res_bad_args.get("success") is False and
      list(calls) == calls_after_l1 and auto_after_bad == 1,
      f"res={res_bad_args} calls={calls}")

check("D3 Level 2 NEVER executes and returns awaiting_approval with UI + /mobile guidance",
      res_l2.get("status") == "awaiting_approval" and res_l2.get("executed") is False and
      res_l2.get("requires_confirmation") is True and
      res_l2.get("permission_level") == "LEVEL_2_CONFIRMATION" and
      "NEXUS AI" in (res_l2.get("message") or "") and "/mobile" in (res_l2.get("message") or "") and
      len(auto_l2) == 0 and list(calls) == calls_after_l1 and
      trace_l2 is not None and trace_l2["source"] == "mcp" and
      trace_l2["status"] == "awaiting_approval" and
      trace_l2["step"] is not None and
      trace_l2["step"]["telemetry_status"] == "paused_for_approval" and
      trace_l2["step"]["approval_required"] is True and
      trace_l2["step"]["permission_level"] == 2,
      f"res={res_l2} calls={calls} trace={trace_l2}")

check("D4 Level 3 and unknown tools return blocked with zero execution calls",
      res_l3.get("status") == "blocked" and res_l3.get("executed") is False and
      res_l3.get("permission_level") == "LEVEL_3_RESTRICTED" and len(auto_l3) == 0 and
      res_shell.get("status") == "blocked" and res_shell.get("executed") is False and
      res_unknown.get("status") == "blocked" and res_unknown.get("executed") is False and
      list(calls) == calls_after_l1 and list(calls) == calls_after_l3 and
      list(calls) == calls_after_blocked and
      trace_l3 is not None and trace_l3["source"] == "mcp" and
      trace_l3["status"] == "blocked" and
      trace_l3["step"] is not None and trace_l3["step"]["telemetry_status"] == "blocked" and
      trace_l3["step"]["permission_level"] == 3,
      f"l3={res_l3} shell={res_shell} unknown={res_unknown} calls={calls} trace={trace_l3}")

completed_status_execs = [
    item for item in mcp_execs
    if any(
        step.get("tool_name") == "get_system_status" and step.get("status") == "completed"
        for step in (item.get("steps") or [])
    )
]
check("D5 Observability source='mcp' traces are listed, filterable, and counted",
      len(mcp_execs) >= 4 and len(chat_execs) == 0 and len(tool_execs) >= 1 and
      len(paused_execs) >= 1 and len(blocked_execs) >= 1 and
      all(item.get("source") == "mcp" for item in mcp_execs) and
      len(completed_status_execs) == 1 and
      (completed_status_execs[0].get("steps") or [{}])[0].get("tool_name") == "get_system_status" and
      summary.get("total_executions", 0) >= 4,
      f"mcp={len(mcp_execs)} tool={len(tool_execs)} paused={len(paused_execs)} blocked={len(blocked_execs)} completed_status={len(completed_status_execs)}")

check("D6 Observability API accepts source=mcp and rejects unknown sources",
      r_obs_mcp.status_code == 200 and len(obs_body) >= 1 and
      all(item.get("source") == "mcp" for item in obs_body) and
      r_obs_bad.status_code == 422,
      f"status={r_obs_mcp.status_code}/{r_obs_bad.status_code}")

obs_jsx = (BACKEND.parent / "frontend" / "src" / "pages" / "Observability.jsx").read_text(encoding="utf-8")
check("D7 Observability UI includes MCP source badge and filter option",
      'mcp: { label: "MCP"' in obs_jsx and '<option value="mcp">MCP</option>' in obs_jsx)


# ==================== Scenario E: Optional HTTP Transport Gate/Auth ====================
print("\n--- Scenario E: HTTP Transport Gate + Bearer Auth ---")
old_http_env = os.environ.get("NEXUS_MCP_HTTP_ENABLED")
os.environ["NEXUS_MCP_HTTP_ENABLED"] = "0"
http_default_off = (client_configs.is_mcp_http_enabled() is False)
http_factory_refuses = expect_raises(mcp_server.create_mcp_http_app, RuntimeError)

raw_token = "mcp-test-remote-token-not-a-real-secret-123456"
os.environ["NEXUS_MCP_HTTP_ENABLED"] = "1"
# Re-use isolated DB; add a valid remote session (hash only stored, like production)
reset()
with Session() as db:
    db.add(RemoteSession(
        device_name="mcp-http-test",
        token_hash=remote_service.hash_secret(raw_token),
        ip_address="127.0.0.1",
        created_at=now,
        last_seen_at=now,
        expires_at=now + timedelta(days=1),
    ))
    db.commit()

http_app = mcp_server.create_mcp_http_app()
init_payload = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-11-25",
        "capabilities": {},
        "clientInfo": {"name": "check_ai_step17", "version": "1.0"},
    },
}
with TestClient(http_app, base_url="http://127.0.0.1:8000") as hc:
    r_no_auth = hc.post("/mcp", json=init_payload)
    r_bad_auth = hc.post("/mcp", json=init_payload, headers={"Authorization": "Bearer wrong-token"})
    r_good_auth = hc.post(
        "/mcp",
        json=init_payload,
        headers={
            "Authorization": f"Bearer {raw_token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        },
    )

remote_http_app = mcp_server.create_mcp_http_app()
with TestClient(
    remote_http_app,
    base_url="http://10.1.2.3:8000",
    client=("10.1.2.3", 50000),
) as remote_client:
    r_remote = remote_client.post(
        "/mcp",
        json=init_payload,
        headers={
            "Authorization": f"Bearer {raw_token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        },
    )

check("E1 HTTP transport is OFF by default and the factory refuses to build",
      http_default_off and http_factory_refuses and
      client_configs.build_mcp_info()["transport"]["streamable_http"]["enabled"] is True)
check("E2 Enabled HTTP transport returns 401 with Bearer challenge when token is missing/invalid",
      r_no_auth.status_code == 401 and r_bad_auth.status_code == 401 and
      "bearer" in (r_no_auth.headers.get("www-authenticate", "").lower()) and
      "bearer" in (r_bad_auth.headers.get("www-authenticate", "").lower()),
      f"no_auth={r_no_auth.status_code} bad={r_bad_auth.status_code} hdr={r_no_auth.headers.get('www-authenticate')}")
check("E3 Valid remote Bearer token from localhost reaches stateless Streamable HTTP MCP",
      r_good_auth.status_code == 200 and "application/json" in r_good_auth.headers.get("content-type", "")
      or r_good_auth.status_code == 200 and "text/event-stream" in r_good_auth.headers.get("content-type", ""),
      f"good={r_good_auth.status_code} ct={r_good_auth.headers.get('content-type')} body={r_good_auth.text[:200]}")
check("E4 Enabled HTTP transport rejects non-local client hosts with 403",
      r_remote.status_code == 403,
      f"remote={r_remote.status_code} body={r_remote.text[:200]}")

if old_http_env is None:
    os.environ.pop("NEXUS_MCP_HTTP_ENABLED", None)
else:
    os.environ["NEXUS_MCP_HTTP_ENABLED"] = old_http_env
os.environ["NEXUS_MCP_HTTP_ENABLED"] = "0"


# ==================== Scenario F: /api/mcp/info ====================
print("\n--- Scenario F: /api/mcp/info Catalog + Snippets + Secret Hygiene ---")
sentinel_groq = "FAKE-GROQ-KEY-SENTINEL-987654321"
sentinel_remote = "FAKE-REMOTE-TOKEN-SENTINEL-123456789"
sentinel_db = "FAKE-DATABASE-URL-SENTINEL-555"
old_groq = os.environ.get("GROQ_API_KEY")
old_remote = os.environ.get("NEXUS_REMOTE_TOKEN")
old_db_env = os.environ.get("DATABASE_URL")
os.environ["GROQ_API_KEY"] = sentinel_groq
os.environ["NEXUS_REMOTE_TOKEN"] = sentinel_remote
os.environ["DATABASE_URL"] = sentinel_db

from app.config import settings as app_settings
old_setting_db = app_settings.database_url
old_setting_cors = app_settings.cors_origins
app_settings.database_url = sentinel_db
app_settings.cors_origins = sentinel_remote
try:
    info_app = FastAPI()
    info_app.include_router(mcp_routes.router)
    info_client = TestClient(info_app)
    r_info_off = info_client.get("/api/mcp/info")
    info_off = r_info_off.json() if r_info_off.status_code == 200 else {}
    os.environ["NEXUS_MCP_HTTP_ENABLED"] = "1"
    r_info_on = info_client.get("/api/mcp/info")
    r_info_text = r_info_on.text
    info_on = r_info_on.json() if r_info_on.status_code == 200 else {}
finally:
    app_settings.database_url = old_setting_db
    app_settings.cors_origins = old_setting_cors

if old_groq is None:
    os.environ.pop("GROQ_API_KEY", None)
else:
    os.environ["GROQ_API_KEY"] = old_groq
if old_remote is None:
    os.environ.pop("NEXUS_REMOTE_TOKEN", None)
else:
    os.environ["NEXUS_REMOTE_TOKEN"] = old_remote
if old_db_env is None:
    os.environ.pop("DATABASE_URL", None)
else:
    os.environ["DATABASE_URL"] = old_db_env
os.environ["NEXUS_MCP_HTTP_ENABLED"] = "0"

snippet_parse_ok = True
parsed_snippets = {}
for key in ("vscode", "cursor", "claude_desktop"):
    entry = (info_off.get("clients") or {}).get(key) or {}
    try:
        parsed = json.loads(entry.get("json") or "")
        parsed_snippets[key] = parsed
        snippet_parse_ok = snippet_parse_ok and parsed == entry.get("config") and bool(parsed)
    except Exception:
        snippet_parse_ok = False

all_snippet_text = "\n".join(str(v) for v in (info_off.get("snippets") or {}).values())
check("F1 GET /api/mcp/info returns catalog, tiers, transports, resources and clients",
      r_info_off.status_code == 200 and
      len(info_off.get("tools", [])) == 11 and
      len(info_off.get("resources", [])) == 6 and
      len(info_off.get("permission_tiers", [])) == 3 and
      {"vscode", "cursor", "claude_desktop"} <= set((info_off.get("clients") or {}).keys()) and
      info_off.get("transport", {}).get("streamable_http", {}).get("default_enabled") is False and
      info_off.get("transport", {}).get("streamable_http", {}).get("enabled") is False and
      info_on.get("transport", {}).get("streamable_http", {}).get("enabled") is True,
      f"status={r_info_off.status_code} body={r_info_off.text[:300]}")
check("F2 client snippets are valid JSON pointing at backend venv Python -m app.mcp.server",
      snippet_parse_ok and
      parsed_snippets.get("vscode", {}).get("servers", {}).get("nexus-ai", {}).get("args") == ["-m", "app.mcp.server"] and
      parsed_snippets.get("cursor", {}).get("mcpServers", {}).get("nexus-ai", {}).get("args") == ["-m", "app.mcp.server"] and
      parsed_snippets.get("claude_desktop", {}).get("mcpServers", {}).get("nexus-ai", {}).get("args") == ["-m", "app.mcp.server"] and
      all("python.exe" in str(parsed_snippets.get(k, {}).get("servers", parsed_snippets.get(k, {}).get("mcpServers", {}))
                                .get("nexus-ai", {}).get("command", "")).lower() or
          parsed_snippets.get(k, {}).get("servers", parsed_snippets.get(k, {}).get("mcpServers", {}))
              .get("nexus-ai", {}).get("command") == sys.executable
          for k in ("vscode", "cursor", "claude_desktop")),
      str(parsed_snippets)[:400])
check("F3 /api/mcp/info and snippets never leak env/database/remote-token sentinel values",
      sentinel_groq not in r_info_text and sentinel_remote not in r_info_text and
      sentinel_db not in r_info_text and
      sentinel_groq not in all_snippet_text and sentinel_remote not in all_snippet_text and
      sentinel_db not in all_snippet_text and raw_token not in r_info_text,
      "sentinel leak detected")


# ==================== Scenario G: Official SDK stdio Smoke (Temp DB) ====================
print("\n--- Scenario G: Official MCP SDK stdio Handshake/Tools/Resources ---")
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


def _tool_payload(result):
    texts = [str(getattr(item, "text", "")) for item in (getattr(result, "content", None) or [])]
    joined = "".join(texts)
    return json.loads(joined) if joined else None


async def _stdio_smoke():
    with tempfile.TemporaryDirectory() as td:
        tmp_dir = Path(td)
        temp_db = tmp_dir / "stdio_smoke.db"
        env = os.environ.copy()
        env["DATABASE_URL"] = f"sqlite:///{temp_db.as_posix()}"
        env["PYTHONPATH"] = str(BACKEND)
        env["NEXUS_MCP_HTTP_ENABLED"] = "0"
        stderr_log = tmp_dir / "stdio_stderr.log"
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "app.mcp.server"],
            cwd=str(BACKEND),
            env=env,
        )
        out = {}
        with stderr_log.open("w", encoding="utf-8") as errlog:
            async with stdio_client(params, errlog=errlog) as (read_stream, write_stream):
                async with ClientSession(read_stream, write_stream) as session:
                    init = await session.initialize()
                    tools_res = await session.list_tools()
                    resources_res = await session.list_resources()
                    routines_res = await session.call_tool("list_routines", {})
                    cap_res = await session.call_tool("create_capture", {
                        "content": "MCP stdio smoke capture about #stdio-smoke",
                        "tags": ["stdio"],
                    })
                    search_res = await session.call_tool("search_knowledge", {
                        "query": "stdio-smoke", "top_k": 3,
                    })
                    blocked_res = await session.call_tool("run_safe_tool", {
                        "tool_name": "delete_file", "args": {"path": "C:/temp/nope.txt"},
                    })
                    resource_read = await session.read_resource("nexus://routines/catalog")
                    out.update({
                        "server_name": getattr(getattr(init, "server_info", None), "name", None) or getattr(getattr(init, "serverInfo", None), "name", None),
                        "tool_names": [t.name for t in tools_res.tools],
                        "resource_uris": [str(r.uri) for r in resources_res.resources],
                        "routines": _tool_payload(routines_res),
                        "capture": _tool_payload(cap_res),
                        "search": _tool_payload(search_res),
                        "blocked": _tool_payload(blocked_res),
                        "resource_read": str(resource_read),
                    })
        out["temp_db_exists"] = temp_db.exists()
        out["stderr_text"] = stderr_log.read_text(encoding="utf-8", errors="replace")
        return out


stdio_result = asyncio.run(_stdio_smoke())
expected_tools = {
    "get_daily_briefing", "search_knowledge", "list_captures", "list_reminders",
    "get_system_alerts", "list_routines", "list_pending_organizer_previews",
    "create_capture", "create_reminder", "create_organizer_preview", "run_safe_tool",
}
check("G1 stdio SDK initialize reports nexus-ai and exposes all 11 tools + 6 resources",
      stdio_result.get("server_name") == "nexus-ai" and
      set(stdio_result.get("tool_names") or []) == expected_tools and
      set(stdio_result.get("resource_uris") or []) == {r["uri"] for r in client_configs.MCP_RESOURCES},
      str(stdio_result.get("server_name")) + " " + str(stdio_result.get("tool_names")))
check("G2 stdio tool calls + resource read work against the temp DB (stdout clean JSON-RPC)",
      (stdio_result.get("routines") or {}).get("count") == 0 and
      (stdio_result.get("capture") or {}).get("source") == "mcp" and
      (stdio_result.get("capture") or {}).get("indexed") is True and
      (stdio_result.get("search") or {}).get("count", 0) >= 1 and
      (stdio_result.get("blocked") or {}).get("status") == "blocked" and
      (stdio_result.get("blocked") or {}).get("executed") is False and
      "routines" in (stdio_result.get("resource_read") or "") and
      stdio_result.get("temp_db_exists") is True and
      "Traceback" not in (stdio_result.get("stderr_text") or ""),
      str(stdio_result)[:500])

_real_db_stat_at_end = None
if REAL_DB.exists():
    _st2 = REAL_DB.stat()
    _real_db_stat_at_end = (_st2.st_mtime_ns, _st2.st_size)
check("G3 real database/nexus.db was not modified by any Step 4 test",
      _real_db_stat_at_start == _real_db_stat_at_end,
      f"before={_real_db_stat_at_start} after={_real_db_stat_at_end}")

print(f"\nTOTAL: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
