"""Observability metrics, execution traces and Safe Replay preparation (Phase 5 Step 1).

All data comes from the existing durable workflow rows/tables in SQLite. This
module never executes a tool itself: `replay_steps` only rebuilds the recorded
automation steps, and the route hands them to `AgentService.start_replay` so
the existing LangGraph workflow, ToolCatalog validation, `execute_action`
permission gate and approval store remain the only execution path.
"""
import json
from typing import Any, Dict, List, Optional

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from app.ai.knowledge_tools import KNOWLEDGE_REGISTRY
from app.ai.memory_tools import MEMORY_REGISTRY
from app.ai.routine_tools import ROUTINE_REGISTRY
from app.ai.workflow_state import permission_number
from app.models.agent_workflow import AgentWorkflow, AgentWorkflowStep

EXECUTION_STATUSES = ("completed", "failed", "paused_for_approval", "cancelled", "blocked", "running")
EXECUTION_SOURCES = ("chat", "routine", "replay", "remote", "scheduler", "trigger", "mcp")
REPLAYABLE_STATUSES = ("completed", "failed", "blocked")

_WORKFLOW_STATUS = {
    "running": "running",
    "processing": "running",
    "awaiting_approval": "paused_for_approval",
    "completed": "completed",
    "reply": "completed",
    "blocked": "blocked",
    "cancelled": "cancelled",
    "expired": "cancelled",
    "error": "failed",
    "failed": "failed",
    "partial": "failed",
}

_STATUS_FILTER_RAW = {
    "completed": ("completed", "reply"),
    "failed": ("error", "failed", "partial"),
    "paused_for_approval": ("awaiting_approval",),
    "cancelled": ("cancelled", "expired"),
    "blocked": ("blocked",),
    "running": ("running", "processing"),
}

_INTERNAL_ACTIONS = frozenset({
    *MEMORY_REGISTRY.keys(), *ROUTINE_REGISTRY.keys(), *KNOWLEDGE_REGISTRY.keys(),
})


class ObservabilityError(Exception):
    status_code = 400

    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        if status_code is not None:
            self.status_code = status_code


class ObservabilityNotFound(ObservabilityError):
    status_code = 404


class ObservabilityConflict(ObservabilityError):
    status_code = 409


def _state_of(row: AgentWorkflow) -> Dict[str, Any]:
    try:
        state = json.loads(row.state_json or "{}")
    except (TypeError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def _workflow_status(row: AgentWorkflow) -> str:
    return _WORKFLOW_STATUS.get(str(row.status or ""), "failed")


def _source_of(row: AgentWorkflow, state: Dict[str, Any]) -> str:
    source = row.source or state.get("source")
    if source in EXECUTION_SOURCES:
        return source
    return "routine" if row.routine_id is not None else "chat"


def _parse_args(raw: Any, fallback: Optional[dict] = None) -> dict:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            value = json.loads(raw or "{}")
            if isinstance(value, dict):
                return value
        except (TypeError, ValueError):
            pass
    return dict(fallback or {})


def _outcome(step: AgentWorkflowStep) -> str:
    value = step.telemetry_status
    if value:
        return str(value)
    return {
        "success": "completed",
        "failed": "failed",
        "invalid_arguments": "failed",
        "paused_for_approval": "paused_for_approval",
        "confirmation_required": "paused_for_approval",
        "cancelled": "cancelled",
        "blocked": "blocked",
        "skipped": "skipped",
        "started": "running",
    }.get(str(step.status or ""), "failed")


def _step_status(run_status: str, workflow_status: str,
                 telemetry: Optional[AgentWorkflowStep]) -> str:
    base = {
        "success": "completed",
        "failed": "failed",
        "invalid_arguments": "failed",
        "blocked": "blocked",
        "cancelled": "cancelled",
        "skipped": "skipped",
        "pending": "pending",
        "confirmation_required": (
            "paused_for_approval" if workflow_status == "paused_for_approval" else "cancelled"
        ),
    }.get(run_status, "failed")
    if telemetry is not None and telemetry.telemetry_status:
        outcome = str(telemetry.telemetry_status)
        if outcome == "paused_for_approval":
            return "paused_for_approval" if workflow_status == "paused_for_approval" else "cancelled"
        if outcome in ("completed", "failed", "cancelled", "blocked"):
            return outcome
    return base


def _build_steps(db: Session, row: AgentWorkflow, state: Dict[str, Any],
                 workflow_status: str, source: str) -> List[Dict[str, Any]]:
    telemetry_rows = list(db.scalars(
        select(AgentWorkflowStep)
        .where(AgentWorkflowStep.execution_id == row.execution_id)
        .order_by(AgentWorkflowStep.step_index)
    ).all())
    by_index = {int(item.step_index): item for item in telemetry_rows}
    used = set()
    steps: List[Dict[str, Any]] = []

    for index, run in enumerate(state.get("runs") or [], 1):
        telemetry = by_index.get(index)
        if telemetry is not None:
            used.add(index)
        action = str(run.get("action") or (telemetry.action if telemetry else "?"))
        arguments = run.get("arguments") if isinstance(run.get("arguments"), dict) else {}
        raw_status = str(run.get("status") or "pending")
        status = _step_status(raw_status, workflow_status, telemetry)
        required = (bool(telemetry.approval_required) if telemetry is not None
                    else raw_status == "confirmation_required")
        granted = bool(telemetry.approval_granted) if telemetry is not None else False
        rejected = bool(telemetry.approval_rejected) if telemetry is not None else False
        level = (telemetry.permission_level if telemetry is not None
                 and telemetry.permission_level is not None
                 else permission_number(run.get("permission_level")))
        duration = (int(telemetry.duration_ms) if telemetry is not None
                    and telemetry.duration_ms is not None else 0)
        error = None
        if telemetry is not None and telemetry.error_message:
            error = str(telemetry.error_message)
        elif status in ("failed", "blocked"):
            error = str(run.get("message") or "").strip() or None
        steps.append({
            "step_index": index,
            "tool_name": action,
            "arguments": arguments,
            "status": status,
            "permission_level": level,
            "approval_required": required,
            "approval_granted": granted,
            "approval_rejected": rejected,
            "duration_ms": max(0, duration),
            "error_message": error,
            "message": str(run.get("message") or ""),
        })

    # Chat and remote workflows can still have queued tool calls after a pause; show them as pending.
    if source in ("chat", "remote") and workflow_status in ("paused_for_approval", "running"):
        next_index = len(steps) + 1
        for entry in state.get("queue") or []:
            while next_index in used:
                next_index += 1
            args = _parse_args(entry.get("raw_arguments"), entry.get("params") or {})
            steps.append({
                "step_index": next_index,
                "tool_name": str(entry.get("name") or "?"),
                "arguments": args,
                "status": "pending",
                "permission_level": None,
                "approval_required": False,
                "approval_granted": False,
                "approval_rejected": False,
                "duration_ms": 0,
                "error_message": None,
                "message": "",
            })
            used.add(next_index)
            next_index += 1

    # Include any orphaned telemetry row (e.g. a crash before a run record was saved).
    for index in sorted(by_index):
        if index in used:
            continue
        telemetry = by_index[index]
        outcome = _outcome(telemetry)
        if outcome == "running":
            outcome = "failed"
        steps.append({
            "step_index": int(telemetry.step_index),
            "tool_name": str(telemetry.action or "?"),
            "arguments": {},
            "status": outcome,
            "permission_level": telemetry.permission_level,
            "approval_required": bool(telemetry.approval_required),
            "approval_granted": bool(telemetry.approval_granted),
            "approval_rejected": bool(telemetry.approval_rejected),
            "duration_ms": max(0, int(telemetry.duration_ms or 0)),
            "error_message": str(telemetry.error_message) if telemetry.error_message else None,
            "message": str(telemetry.error_message or ""),
        })
    steps.sort(key=lambda item: item["step_index"])
    return steps


def _execution_payload(db: Session, row: AgentWorkflow) -> Dict[str, Any]:
    state = _state_of(row)
    workflow_status = _workflow_status(row)
    source = _source_of(row, state)
    steps = _build_steps(db, row, state, workflow_status, source)
    pending = state.get("pending_action") if row.status == "awaiting_approval" else None
    return {
        "execution_id": row.execution_id,
        "conversation_id": row.conversation_id or "default",
        "source": source,
        "replayed_from_execution_id": (
            row.replayed_from_execution_id or state.get("replayed_from_execution_id")
        ),
        "routine_id": row.routine_id,
        "routine_name": row.routine_name,
        "command": str(state.get("command") or ""),
        "status": workflow_status,
        "duration_ms": max(0, int(row.duration_ms)) if row.duration_ms is not None else 0,
        "error_message": row.error_message or state.get("execution_error") or None,
        "approval_required": any(step["approval_required"] for step in steps),
        "approval_granted": any(step["approval_granted"] for step in steps),
        "approval_rejected": any(step["approval_rejected"] for step in steps),
        "pending_action": pending,
        "step_count": len(steps),
        "steps": steps,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def summary(db: Session) -> Dict[str, Any]:
    rows = list(db.scalars(select(AgentWorkflow)).all())
    steps = list(db.scalars(select(AgentWorkflowStep)).all())
    total = len(rows)
    completed = sum(1 for row in rows if _workflow_status(row) == "completed")
    durations = [max(0, int(row.duration_ms)) for row in rows if row.duration_ms is not None]
    avg_duration = round(sum(durations) / len(durations), 2) if durations else 0.0

    approvals_required = sum(1 for step in steps if step.approval_required)
    approvals_approved = sum(1 for step in steps if step.approval_granted)
    approvals_cancelled = sum(1 for step in steps if step.approval_rejected)
    level3_blocked = sum(
        1 for step in steps
        if _outcome(step) == "blocked" and step.permission_level == 3
    )

    groups: Dict[str, Dict[str, int]] = {}
    for step in steps:
        outcome = _outcome(step)
        if outcome not in ("completed", "failed"):
            continue
        name = str(step.action or "?")
        group = groups.setdefault(name, {"calls": 0, "completed": 0, "failures": 0, "latency": 0})
        group["calls"] += 1
        if outcome == "completed":
            group["completed"] += 1
        else:
            group["failures"] += 1
        group["latency"] += max(0, int(step.duration_ms or 0))

    tools = []
    for name in sorted(groups, key=lambda key: (-groups[key]["calls"], key)):
        group = groups[name]
        calls = group["calls"]
        tools.append({
            "tool_name": name,
            "calls": calls,
            "failures": group["failures"],
            "success_rate": round(group["completed"] * 100.0 / calls, 2) if calls else 0.0,
            "avg_latency_ms": round(group["latency"] / calls, 2) if calls else 0.0,
        })

    return {
        "total_executions": total,
        "completed_executions": completed,
        "success_rate": round(completed * 100.0 / total, 2) if total else 0.0,
        "avg_workflow_duration_ms": avg_duration,
        "approvals_required": approvals_required,
        "approvals_approved": approvals_approved,
        "approvals_cancelled": approvals_cancelled,
        "level3_blocked": level3_blocked,
        "tools": tools,
    }


def list_executions(db: Session, *, status: Optional[str] = None,
                    tool_name: Optional[str] = None, source: Optional[str] = None,
                    limit: int = 50) -> List[Dict[str, Any]]:
    if status and status not in _STATUS_FILTER_RAW:
        raise ObservabilityError("Unknown execution status filter.")
    if source and source not in EXECUTION_SOURCES:
        raise ObservabilityError("Unknown execution source filter.")
    limit = max(1, min(int(limit), 200))
    stmt = select(AgentWorkflow)
    if status:
        stmt = stmt.where(AgentWorkflow.status.in_(_STATUS_FILTER_RAW[status]))
    if source:
        stmt = stmt.where(AgentWorkflow.source == source)
    if tool_name and tool_name.strip():
        name = tool_name.strip()
        stmt = stmt.where(exists(select(AgentWorkflowStep.id).where(
            AgentWorkflowStep.execution_id == AgentWorkflow.execution_id,
            AgentWorkflowStep.action == name,
        )))
    stmt = stmt.order_by(
        AgentWorkflow.created_at.desc(), AgentWorkflow.execution_id.desc()
    ).limit(limit)
    rows = list(db.scalars(stmt).all())
    return [_execution_payload(db, row) for row in rows]


def get_execution(db: Session, execution_id: str) -> Dict[str, Any]:
    row = db.get(AgentWorkflow, execution_id)
    if row is None:
        raise ObservabilityNotFound("Execution not found")
    return _execution_payload(db, row)


def replay_steps(db: Session, execution_id: str) -> List[Dict[str, Any]]:
    """Return the recorded automation steps to replay; safety checks happen in the graph."""
    row = db.get(AgentWorkflow, execution_id)
    if row is None:
        raise ObservabilityNotFound("Execution not found")
    if _workflow_status(row) not in REPLAYABLE_STATUSES:
        raise ObservabilityConflict(
            "Only completed, failed or blocked executions can be replayed."
        )
    state = _state_of(row)
    steps: List[Dict[str, Any]] = []
    for run in state.get("runs") or []:
        action = str(run.get("action") or "").strip()
        if not action or action in _INTERNAL_ACTIONS:
            continue
        if str(run.get("permission_level") or "").lower() == "internal":
            continue
        raw_status = str(run.get("status") or "")
        if raw_status in ("pending", "cancelled", "confirmation_required"):
            continue
        arguments = run.get("arguments") if isinstance(run.get("arguments"), dict) else {}
        steps.append({"action": action, "arguments": dict(arguments)})
    if not steps:
        raise ObservabilityConflict("This execution has no tool steps to replay.")
    return steps
