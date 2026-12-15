"""Smart Routines API (Phase 4 Step 3).

All validation and storage live in `app.services.routine_service`; these routes
only translate HTTP. A run goes through the same workflow graph, permission gate
and approval store as the AI agent, never a second executor.
"""
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from app.ai.agent_service import AgentService
from app.database import get_db
from app.routes.agent_routes import get_agent_service
from app.schemas.routine import (
    RoutineCreate,
    RoutineExecutionOut,
    RoutineOut,
    RoutineToolOut,
    RoutineUpdate,
)
from app.services import routine_service as svc

router = APIRouter(prefix="/api/routines", tags=["Routines"])


def _http(exc: svc.RoutineError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


@router.get("", response_model=list[RoutineOut])
def list_routines(db: Session = Depends(get_db)):
    return svc.list_routines(db)


@router.get("/tools", response_model=list[RoutineToolOut])
def routine_tools():
    """Builder catalog: only real registered tools, never Level 3."""
    return svc.tool_catalog()


@router.get("/executions", response_model=list[RoutineExecutionOut])
def list_executions(limit: int = Query(20, ge=1, le=100), db: Session = Depends(get_db)):
    """Recent routine runs, newest first (dashboard restore)."""
    return svc.list_executions(db, limit)


@router.get("/executions/{execution_id}", response_model=RoutineExecutionOut)
def get_execution(execution_id: str, db: Session = Depends(get_db)):
    try:
        return svc.execution_view(db, execution_id)
    except svc.RoutineError as exc:
        raise _http(exc) from None


@router.post("", response_model=RoutineOut, status_code=201)
def create_routine(data: RoutineCreate, db: Session = Depends(get_db)):
    try:
        return svc.create_routine(db, data)
    except svc.RoutineError as exc:
        raise _http(exc) from None


@router.post("/{routine_id}/run", response_model=RoutineExecutionOut)
def api_run_routine(routine_id: int, db: Session = Depends(get_db),
                    agent: AgentService = Depends(get_agent_service)):
    """Run a routine through the existing workflow graph and permission gate."""
    try:
        state = agent.start_routine(db, routine_id)
    except svc.RoutineError as exc:
        raise _http(exc) from None
    return svc.execution_view(db, state["execution_id"])


@router.get("/{routine_id}", response_model=RoutineOut)
def get_routine(routine_id: int, db: Session = Depends(get_db)):
    try:
        return svc.snapshot(svc.get_routine(db, routine_id))
    except svc.RoutineError as exc:
        raise _http(exc) from None


@router.put("/{routine_id}", response_model=RoutineOut)
def update_routine(routine_id: int, data: RoutineUpdate, db: Session = Depends(get_db)):
    try:
        return svc.update_routine(db, routine_id, data)
    except svc.RoutineError as exc:
        raise _http(exc) from None


@router.delete("/{routine_id}", status_code=204)
def delete_routine(routine_id: int, db: Session = Depends(get_db)):
    try:
        svc.delete_routine(db, routine_id)
    except svc.RoutineError as exc:
        raise _http(exc) from None
    return Response(status_code=204)
