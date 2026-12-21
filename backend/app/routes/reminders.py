"""Smart Reminders & Daily Briefing API (Phase 7 Step 1).

All parsing, repeat rollover, firing logic, and briefing aggregation live in
`app.services.reminder_service`.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.reminder import (
    BriefingOut,
    ReminderCreate,
    ReminderOut,
    RemindersListOut,
    ReminderSnoozeIn,
    ReminderUpdate,
)
from app.services import reminder_service as svc

router = APIRouter(prefix="/api/reminders", tags=["Reminders"])
briefing_router = APIRouter(prefix="/api", tags=["Briefing"])


def _http(exc: svc.ReminderError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


@router.get("", response_model=RemindersListOut)
def list_reminders(
    status_filter: Optional[str] = Query(default=None, alias="status"),
    include_done: bool = Query(default=False),
    db: Session = Depends(get_db),
):
    try:
        return svc.list_reminders(db, status=status_filter, include_done=include_done)
    except svc.ReminderError as exc:
        raise _http(exc) from None


@router.post("", response_model=ReminderOut, status_code=status.HTTP_201_CREATED)
def create_reminder(data: ReminderCreate, db: Session = Depends(get_db)):
    try:
        return svc.create_reminder(db, data)
    except svc.ReminderError as exc:
        raise _http(exc) from None


@router.patch("/{reminder_id}", response_model=ReminderOut)
def update_reminder(
    reminder_id: int,
    data: ReminderUpdate,
    db: Session = Depends(get_db),
):
    try:
        return svc.update_reminder(db, reminder_id, data)
    except svc.ReminderError as exc:
        raise _http(exc) from None


@router.post("/{reminder_id}/complete", response_model=ReminderOut)
def complete_reminder(reminder_id: int, db: Session = Depends(get_db)):
    try:
        return svc.complete_reminder(db, reminder_id)
    except svc.ReminderError as exc:
        raise _http(exc) from None


@router.post("/{reminder_id}/snooze", response_model=ReminderOut)
def snooze_reminder(
    reminder_id: int,
    data: ReminderSnoozeIn = ReminderSnoozeIn(),
    db: Session = Depends(get_db),
):
    try:
        return svc.snooze_reminder(db, reminder_id, minutes=data.minutes)
    except svc.ReminderError as exc:
        raise _http(exc) from None


@router.delete("/{reminder_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_reminder(reminder_id: int, db: Session = Depends(get_db)):
    try:
        svc.delete_reminder(db, reminder_id)
    except svc.ReminderError as exc:
        raise _http(exc) from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@briefing_router.get("/briefing", response_model=BriefingOut)
def get_daily_briefing(db: Session = Depends(get_db)):
    return svc.build_daily_briefing(db)
