"""Observability API (Phase 5 Step 1).

Reads durable workflow telemetry and exposes summary metrics, filterable
execution traces and Safe Replay. Replay uses `AgentService.start_replay`, which
runs the existing LangGraph workflow and permission/approval gate.
"""
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.ai.agent_service import AgentService
from app.database import get_db
from app.routes.agent_routes import get_agent_service
from app.schemas.observability import ExecutionOut, ObservabilitySummaryOut
from app.services import observability_service as svc

router = APIRouter(prefix="/api/observability", tags=["Observability"])

ExecutionStatus = Literal["completed", "failed", "paused_for_approval", "cancelled", "blocked", "running"]
ExecutionSource = Literal["chat", "routine", "replay", "remote", "scheduler", "trigger", "mcp"]


def _http(exc: svc.ObservabilityError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


@router.get("/summary", response_model=ObservabilitySummaryOut)
def observability_summary(db: Session = Depends(get_db)):
    return svc.summary(db)


@router.get("/executions", response_model=list[ExecutionOut])
def observability_executions(
    status: Optional[ExecutionStatus] = Query(None),
    tool_name: Optional[str] = Query(None, max_length=100),
    source: Optional[ExecutionSource] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
):
    try:
        return svc.list_executions(db, status=status, tool_name=tool_name,
                                   source=source, limit=limit)
    except svc.ObservabilityError as exc:
        raise _http(exc) from None


@router.get("/executions/{execution_id}", response_model=ExecutionOut)
def observability_execution(execution_id: str, db: Session = Depends(get_db)):
    try:
        return svc.get_execution(db, execution_id)
    except svc.ObservabilityError as exc:
        raise _http(exc) from None


@router.post("/executions/{execution_id}/replay", response_model=ExecutionOut)
def replay_execution(execution_id: str, db: Session = Depends(get_db),
                     agent: AgentService = Depends(get_agent_service)):
    try:
        steps = svc.replay_steps(db, execution_id)
        state = agent.start_replay(db, execution_id, steps)
    except svc.ObservabilityError as exc:
        raise _http(exc) from None
    return svc.get_execution(db, state["execution_id"])
