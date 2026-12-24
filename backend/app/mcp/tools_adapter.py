"""Transport-decoupled MCP tool adapter (Phase 7 Step 4).

Every function in this module is pure Python + SQLAlchemy and takes an explicit
`Session`. Nothing here imports the MCP SDK, so the complete tool surface can be
tested offline against in-memory SQLite and mocks.

Safety invariants:
- Read-only tools only read NEXUS's own SQLite tables / existing safe summaries.
- Capture/reminder writes reuse the existing validation and RAG sync services.
- Organizer previews are strictly read-only dry-runs using the existing guards.
- `run_safe_tool` always goes through `app.automation.permissions`; Level 2 is
  never executed (returns `awaiting_approval`), Level 3 is never executed
  (returns `blocked`), and only Level 1 reaches the existing executor.
- No `.env` values, API keys, remote Bearer tokens or arbitrary file contents
  are ever returned by any adapter function.
"""
from __future__ import annotations

import json
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.tool_schemas import ToolArgumentError, ToolCatalog
from app.ai.workflow_state import permission_number, step_signature
from app.ai.workflow_store import WorkflowStore
from app.automation import executor as automation_executor
from app.automation.permissions import check_permission
from app.automation.registry import TOOL_REGISTRY
from app.models.organizer import OrganizerRun
from app.schemas.reminder import ReminderCreate
from app.services import (
    capture_service,
    knowledge_service,
    memory_graph_service,
    organizer_service,
    reminder_service,
    routine_service,
    watchdog_service,
)

log = logging.getLogger(__name__)

MCP_SOURCE = "mcp"
MCP_SEARCH_DEFAULT_TOP_K = 5
MCP_SEARCH_MIN_TOP_K = 1
MCP_SEARCH_MAX_TOP_K = 15
MCP_CAPTURE_DEFAULT_LIMIT = 20
MCP_CAPTURE_MAX_LIMIT = 100
MCP_ALERTS_LIMIT = 25
MCP_ORGANIZER_PREVIEW_LIMIT = 25

_LEVEL_RANK = {
    "LEVEL_1_SAFE": 1,
    "LEVEL_2_CONFIRMATION": 2,
    "LEVEL_3_RESTRICTED": 3,
}


# ---------------------------------------------------------------------------
# JSON-safe serialization helpers
# ---------------------------------------------------------------------------
def _iso(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, datetime):
        return _iso(value)
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        try:
            return _json_safe(model_dump(mode="json"))
        except Exception:
            pass
    return str(value)


def _reminder_view(row: Any) -> Dict[str, Any]:
    return {
        "id": row.id,
        "title": row.title,
        "notes": row.notes,
        "due_at": _iso(row.due_at),
        "repeat": row.repeat,
        "status": row.status,
        "notified_desktop": bool(row.notified_desktop),
        "fired_at": _iso(row.fired_at),
        "completed_at": _iso(row.completed_at),
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def _alert_view(row: Any) -> Dict[str, Any]:
    return {
        "id": row.id,
        "rule_id": row.rule_id,
        "metric": row.metric,
        "observed_value": row.observed_value,
        "threshold": row.threshold,
        "severity": row.severity,
        "message": row.message,
        "notified_desktop": bool(row.notified_desktop),
        "acknowledged": bool(row.acknowledged),
        "acknowledged_at": _iso(row.acknowledged_at),
        "created_at": _iso(row.created_at),
    }


def _clamp_int(value: Any, default: int, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(low, min(number, high))


# ---------------------------------------------------------------------------
# Read-only tools
# ---------------------------------------------------------------------------
def get_daily_briefing(db: Session) -> Dict[str, Any]:
    """Return the offline daily briefing snapshot with JSON-safe reminders."""
    brief = reminder_service.build_daily_briefing(db)
    output = dict(brief)
    output["overdue_reminders"] = [
        _reminder_view(row) for row in (brief.get("overdue_reminders") or [])
    ]
    output["today_reminders"] = [
        _reminder_view(row) for row in (brief.get("today_reminders") or [])
    ]
    return _json_safe(output)


def search_knowledge(db: Session, query: str, top_k: int = MCP_SEARCH_DEFAULT_TOP_K) -> Dict[str, Any]:
    """Search the local BM25 knowledge base and return titles, snippets and citations."""
    limit = _clamp_int(top_k, MCP_SEARCH_DEFAULT_TOP_K, MCP_SEARCH_MIN_TOP_K, MCP_SEARCH_MAX_TOP_K)
    result = knowledge_service.search(db, query, top_k=limit)
    hits: List[Dict[str, Any]] = []
    for hit in result.get("results") or []:
        content = str(hit.get("content") or "")
        hits.append({
            "document_id": hit.get("document_id"),
            "chunk_index": hit.get("chunk_index"),
            "title": str(hit.get("title") or ""),
            "snippet": content,
            "content": content,
            "citation": str(hit.get("citation") or ""),
            "score": hit.get("score"),
        })
    return {
        "query": result.get("query", ""),
        "top_k": result.get("top_k", limit),
        "count": len(hits),
        "results": hits,
    }


def list_captures(db: Session, q: str = "", kind: str = "", limit: int = MCP_CAPTURE_DEFAULT_LIMIT) -> Dict[str, Any]:
    """List active (non-archived) captures with optional keyword/kind filters."""
    safe_limit = _clamp_int(limit, MCP_CAPTURE_DEFAULT_LIMIT, 1, MCP_CAPTURE_MAX_LIMIT)
    result = capture_service.list_captures(
        db,
        q=str(q or ""),
        kind=str(kind or "") or None,
        include_archived=False,
    )
    items = [_json_safe(item) for item in (result.get("items") or [])[:safe_limit]]
    return {
        "items": items,
        "count": len(items),
        "total": int(result.get("total", len(items))),
        "counts": _json_safe(result.get("counts") or {}),
        "limit": safe_limit,
    }


def list_reminders(db: Session, include_done: bool = False) -> Dict[str, Any]:
    """List reminders plus the current due count."""
    result = reminder_service.list_reminders(db, include_done=bool(include_done))
    rows = [_reminder_view(row) for row in (result.get("reminders") or [])]
    return {
        "reminders": rows,
        "count": len(rows),
        "due_count": int(result.get("due_count") or 0),
        "include_done": bool(include_done),
    }


def get_system_alerts(db: Session, unacknowledged_only: bool = True) -> Dict[str, Any]:
    """Return a live health snapshot plus watchdog alert events."""
    snapshot = watchdog_service.read_metrics_snapshot(db)
    result = watchdog_service.list_events(
        db,
        unacknowledged_only=bool(unacknowledged_only),
        limit=MCP_ALERTS_LIMIT,
    )
    alerts = [_alert_view(row) for row in (result.get("events") or [])]
    return {
        "health": _json_safe(snapshot),
        "alerts": alerts,
        "count": len(alerts),
        "unacknowledged_count": int(result.get("unacknowledged_count") or 0),
        "unacknowledged_only": bool(unacknowledged_only),
    }


def list_routines(db: Session) -> Dict[str, Any]:
    """List saved routines with step counts and highest permission level."""
    routines: List[Dict[str, Any]] = []
    for snap in routine_service.list_routines(db):
        level = str(snap.get("level") or "LEVEL_1_SAFE")
        steps = snap.get("steps") or []
        routines.append({
            "id": snap.get("id"),
            "name": snap.get("name"),
            "description": snap.get("description") or "",
            "icon": snap.get("icon"),
            "category": snap.get("category"),
            "is_builtin": bool(snap.get("is_builtin")),
            "step_count": int(snap.get("step_count", len(steps))),
            "max_permission_level": level,
            "max_permission_rank": _LEVEL_RANK.get(level, 1),
            "level": level,
            "available": bool(snap.get("available")),
            "steps": [
                {
                    "action": step.get("action"),
                    "label": step.get("label"),
                    "level": step.get("level"),
                    "allowed": bool(step.get("allowed")),
                }
                for step in steps
                if isinstance(step, dict)
            ],
            "created_at": _iso(snap.get("created_at")),
            "updated_at": _iso(snap.get("updated_at")),
        })
    return {"routines": routines, "count": len(routines)}


def list_pending_organizer_previews(db: Session) -> Dict[str, Any]:
    """Return only organizer dry-run previews; never applied/undone runs."""
    rows = list(db.scalars(
        select(OrganizerRun)
        .where(OrganizerRun.status == "preview")
        .order_by(OrganizerRun.created_at.desc(), OrganizerRun.id.desc())
        .limit(MCP_ORGANIZER_PREVIEW_LIMIT)
    ).all())
    previews = [_json_safe(organizer_service.run_summary_view(row)) for row in rows]
    return {"previews": previews, "count": len(previews)}


# ---------------------------------------------------------------------------
# Safe write / action tools
# ---------------------------------------------------------------------------
def create_capture(
    db: Session,
    content: str,
    kind: str = "",
    title: str = "",
    tags: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Create an MCP-sourced capture with the existing validation + RAG sync."""
    kind_value = str(kind or "").strip() or None
    title_value = str(title or "").strip() or None
    tag_value = list(tags) if isinstance(tags, (list, tuple)) else None
    created = capture_service.create_capture(
        db,
        kind=kind_value,
        title=title_value,
        content=content,
        tags=tag_value,
        source=MCP_SOURCE,
    )
    return _json_safe(created)


def create_reminder(
    db: Session,
    title: str,
    due_at: str,
    repeat: str = "none",
    notes: str = "",
) -> Dict[str, Any]:
    """Create a reminder using the existing quick-time parser and schema."""
    clean_repeat = str(repeat or "none").strip().lower() or "none"
    clean_notes = str(notes or "").strip() or None
    data = ReminderCreate(
        title=title,
        due_at=due_at,
        repeat=clean_repeat,
        notes=clean_notes,
    )
    row = reminder_service.create_reminder(db, data)
    return _reminder_view(row)


def create_organizer_preview(db: Session, source_dir: str) -> Dict[str, Any]:
    """Run a read-only organizer preview; never applies, moves or deletes files."""
    row = organizer_service.create_preview_run(db, source_dir=source_dir)
    return _json_safe(organizer_service.run_detail_view(row))


# ---------------------------------------------------------------------------
# Temporal Personal Memory Graph tools (Phase 8 Step 2)
# ---------------------------------------------------------------------------
def query_memory_current(db: Session, q: str = "", subject: str = "", limit: int = 20) -> Dict[str, Any]:
    """Read-only: active memory facts with optional keyword/subject filters."""
    safe_limit = _clamp_int(limit, 20, 1, 100)
    result = memory_graph_service.query_current_facts(
        db,
        q=str(q or ""),
        subject=str(subject or ""),
        limit=safe_limit,
    )
    return _json_safe(result)


def query_memory_as_of(
    db: Session,
    at_iso: str,
    q: str = "",
    subject: str = "",
    limit: int = 20,
) -> Dict[str, Any]:
    """Read-only: facts valid at an ISO-8601 instant."""
    safe_limit = _clamp_int(limit, 20, 1, 100)
    result = memory_graph_service.query_facts_as_of(
        db,
        at_iso,
        q=str(q or ""),
        subject=str(subject or ""),
        limit=safe_limit,
    )
    return _json_safe(result)


def get_memory_timeline(db: Session, subject: str = "", predicate: str = "") -> Dict[str, Any]:
    """Read-only: ordered v1..vN evolution chain for a subject/predicate."""
    result = memory_graph_service.get_fact_timeline(
        db,
        subject=str(subject or ""),
        predicate=str(predicate or ""),
    )
    return _json_safe(result)


def remember_fact(
    db: Session,
    subject: str,
    predicate: str,
    object_value: str,
    entity_type: str = "decision",
    supersede_existing: bool = False,
) -> Dict[str, Any]:
    """Secret-guarded, conflict-safe MCP write with source='mcp' observability."""
    started = time.perf_counter()
    try:
        result = memory_graph_service.add_memory_fact(
            db,
            subject,
            predicate,
            object_value,
            entity_type=entity_type,
            cardinality="single",
            source_type=MCP_SOURCE,
            supersede_existing=bool(supersede_existing),
        )
    except memory_graph_service.MemoryGraphError as exc:
        duration_ms = int((time.perf_counter() - started) * 1000)
        # Never pass raw arguments on failure: a rejected write may contain a secret.
        safe_arguments = {"blocked": True}
        _record_mcp_trace(
            db,
            action="remember_fact",
            arguments=safe_arguments,
            workflow_status="failed",
            run_status="blocked_secret" if isinstance(exc, memory_graph_service.MemorySecretError) else "invalid",
            permission_level="LEVEL_1_SAFE",
            message=str(exc),
            duration_ms=duration_ms,
            executed=False,
        )
        raise

    duration_ms = int((time.perf_counter() - started) * 1000)
    status_value = str(result.get("status") or "created")
    is_conflict = status_value == "conflict"
    message = str(result.get("message") or "")
    execution_id = _record_mcp_trace(
        db,
        action="remember_fact",
        arguments={
            "subject": subject,
            "predicate": predicate,
            "object_value": object_value,
            "entity_type": entity_type,
            "supersede_existing": bool(supersede_existing),
        },
        workflow_status="failed" if is_conflict else "completed",
        run_status="conflict" if is_conflict else "success",
        permission_level="LEVEL_1_SAFE",
        message=message,
        duration_ms=duration_ms,
        executed=not is_conflict,
    )
    output = dict(result)
    output["source"] = MCP_SOURCE
    if execution_id:
        output["execution_id"] = execution_id
    return _json_safe(output)


# ---------------------------------------------------------------------------
# MCP execution observability + permission-gated automation tool
# ---------------------------------------------------------------------------
def _record_mcp_trace(
    db: Session,
    *,
    action: str,
    arguments: Dict[str, Any],
    workflow_status: str,
    run_status: str,
    permission_level: str,
    message: str,
    duration_ms: int,
    executed: bool,
) -> Optional[str]:
    """Persist an `AgentWorkflow` + step trace with source='mcp' for Observability."""
    try:
        execution_id = f"mcp-{uuid.uuid4().hex[:24]}"
        safe_action = str(action or "unknown")[:100]
        started_at = time.time() - max(0.0, duration_ms / 1000.0)
        state = {
            "execution_id": execution_id,
            "thread_id": execution_id,
            "conversation_id": "mcp",
            "command": f"mcp:{safe_action}",
            "source": MCP_SOURCE,
            "status": workflow_status,
            "started_at": started_at,
            "runs": [{
                "action": safe_action,
                "arguments": _json_safe(arguments or {}),
                "params": _json_safe(arguments or {}),
                "status": run_status,
                "permission_level": permission_level,
                "message": str(message or ""),
                "executed": bool(executed),
            }],
            "queue": [],
        }
        store = WorkflowStore(db)
        store.save(state)
        signature = step_signature(execution_id, 1, safe_action, arguments or {})
        level_number = permission_number(permission_level)

        if workflow_status == "awaiting_approval":
            store.record_pause(execution_id, 1, safe_action, signature,
                               level_number or 2, duration_ms)
        elif workflow_status == "blocked":
            store.record_blocked(execution_id, 1, safe_action, signature,
                                 level_number or 3, message, duration_ms)
        elif not executed:
            store.record_failed_step(execution_id, 1, safe_action, message,
                                     level_number, duration_ms)
        else:
            if not store.begin_step(execution_id, 1, safe_action, signature):
                return execution_id
            store.finish_step(
                execution_id,
                1,
                "success" if run_status == "success" else "failed",
                duration_ms=duration_ms,
                permission_level=level_number,
                error_message=None if run_status == "success" else message,
            )
        return execution_id
    except Exception:
        log.warning("Could not write MCP execution trace", exc_info=True)
        try:
            db.rollback()
        except Exception:
            pass
        return None


def run_safe_tool(db: Session, tool_name: str, args: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Run an automation tool only when the existing permission gate allows it.

    - Level 1: validate arguments, execute via `execute_action`, log to
      `AutomationLog`, and write an Observability trace with source='mcp'.
    - Level 2: never execute; return `status='awaiting_approval'` with UI/`/mobile`
      guidance.
    - Level 3 / unknown: never execute; return `status='blocked'`.
    """
    name = str(tool_name or "").strip()[:100]
    raw_args: Dict[str, Any] = args if isinstance(args, dict) else {}
    perm = check_permission(name, confirmed=False)
    level = str(perm.get("level") or "LEVEL_3_RESTRICTED")
    allowed = bool(perm.get("allowed"))
    requires_confirmation = bool(perm.get("requires_confirmation"))
    perm_message = str(perm.get("message") or "")

    # Level 2 — never touch executor or tool registry.
    if requires_confirmation:
        started = time.perf_counter()
        message = (
            f"Action '{name}' requires user confirmation and was NOT executed by MCP. "
            "Open the NEXUS AI desktop app or the /mobile approvals view to review and approve it."
        )
        duration_ms = int((time.perf_counter() - started) * 1000)
        execution_id = _record_mcp_trace(
            db,
            action=name,
            arguments=raw_args,
            workflow_status="awaiting_approval",
            run_status="confirmation_required",
            permission_level=level,
            message=message,
            duration_ms=duration_ms,
            executed=False,
        )
        result = {
            "success": False,
            "action": name,
            "tool_name": name,
            "status": "awaiting_approval",
            "permission_level": level,
            "requires_confirmation": True,
            "executed": False,
            "message": message,
            "approval_route": "/mobile",
            "approval_hint": "Approve or reject this action in the NEXUS AI UI (Approvals) or /mobile.",
        }
        if execution_id:
            result["execution_id"] = execution_id
        return result

    # Level 3 / unknown / restricted — zero execution calls.
    if not allowed or level == "LEVEL_3_RESTRICTED":
        started = time.perf_counter()
        if not name:
            message = "Tool name is required."
        else:
            message = f"{perm_message} It was NOT executed by MCP.".strip()
        duration_ms = int((time.perf_counter() - started) * 1000)
        execution_id = _record_mcp_trace(
            db,
            action=name or "unknown",
            arguments=raw_args,
            workflow_status="blocked",
            run_status="blocked",
            permission_level="LEVEL_3_RESTRICTED",
            message=message,
            duration_ms=duration_ms,
            executed=False,
        )
        result = {
            "success": False,
            "action": name,
            "tool_name": name,
            "status": "blocked",
            "permission_level": "LEVEL_3_RESTRICTED",
            "requires_confirmation": False,
            "executed": False,
            "message": message,
        }
        if execution_id:
            result["execution_id"] = execution_id
        return result

    # Level 1 — validate arguments with the existing catalog before execution.
    catalog = ToolCatalog(TOOL_REGISTRY)
    try:
        params = catalog.validate(name, raw_args)
    except ToolArgumentError as exc:
        started = time.perf_counter()
        message = str(exc)
        duration_ms = int((time.perf_counter() - started) * 1000)
        execution_id = _record_mcp_trace(
            db,
            action=name,
            arguments=raw_args,
            workflow_status="failed",
            run_status="invalid_arguments",
            permission_level=level,
            message=message,
            duration_ms=duration_ms,
            executed=False,
        )
        result = {
            "success": False,
            "action": name,
            "tool_name": name,
            "status": "invalid_arguments",
            "permission_level": level,
            "requires_confirmation": False,
            "executed": False,
            "message": message,
            "data": None,
        }
        if execution_id:
            result["execution_id"] = execution_id
        return result

    started = time.perf_counter()
    command_text = f"mcp:{name} {json.dumps(params, ensure_ascii=False, default=str)}"[:1000]
    exec_result = automation_executor.execute_action(
        db, name, params, command_text, confirmed=False
    )
    duration_ms = int((time.perf_counter() - started) * 1000)
    succeeded = bool(exec_result.get("success"))
    message = str(exec_result.get("message") or "")
    execution_id = _record_mcp_trace(
        db,
        action=name,
        arguments=params,
        workflow_status="completed" if succeeded else "failed",
        run_status="success" if succeeded else "failed",
        permission_level=level,
        message=message,
        duration_ms=duration_ms,
        executed=True,
    )
    result = dict(exec_result)
    result.update({
        "tool_name": name,
        "executed": True,
        "source": MCP_SOURCE,
    })
    if execution_id:
        result["execution_id"] = execution_id
    return result
