"""Automated Background Routine Scheduler API (Phase 6 Step 1).

All schedule calculations, duplicate-run guards, and execution tracking live in
`app.services.scheduler_service`. Every run goes through the existing Smart
Routine / LangGraph workflow and 3-level permission gate.
"""
from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.ai.agent_service import AgentService
from app.database import get_db
from app.routes.agent_routes import get_agent_service
from app.schemas.schedule import ScheduleCreate, ScheduleOut, ScheduleRunOut, ScheduleUpdate
from app.services import scheduler_service as svc

router = APIRouter(prefix="/api/schedules", tags=["Schedules"])


def _http(exc: svc.SchedulerError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


@router.get("", response_model=list[ScheduleOut])
def list_schedules(db: Session = Depends(get_db)):
    return svc.list_schedules(db)


@router.post("", response_model=ScheduleOut, status_code=status.HTTP_201_CREATED)
def create_schedule(data: ScheduleCreate, db: Session = Depends(get_db)):
    try:
        return svc.create_schedule(db, data)
    except svc.SchedulerError as exc:
        raise _http(exc) from None


@router.patch("/{schedule_id}", response_model=ScheduleOut)
def update_schedule(
    schedule_id: int,
    data: ScheduleUpdate,
    db: Session = Depends(get_db),
):
    try:
        return svc.update_schedule(db, schedule_id, data)
    except svc.SchedulerError as exc:
        raise _http(exc) from None


@router.post("/{schedule_id}/run-now", response_model=ScheduleRunOut)
def run_schedule_now(
    schedule_id: int,
    db: Session = Depends(get_db),
    agent: AgentService = Depends(get_agent_service),
):
    try:
        return svc.run_schedule_now(db, agent, schedule_id)
    except svc.SchedulerError as exc:
        raise _http(exc) from None


@router.delete("/{schedule_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_schedule(schedule_id: int, db: Session = Depends(get_db)):
    try:
        svc.delete_schedule(db, schedule_id)
    except svc.SchedulerError as exc:
        raise _http(exc) from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)
