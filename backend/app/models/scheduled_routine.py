"""Scheduled Smart Routines table (Phase 6 Step 1).

Stores recurring triggers (`daily`, `weekdays`, `interval`) pointing at real
`routines.id` rows. Execution always goes through the existing Smart Routine /
LangGraph workflow and 3-level safety gate — unattended Level 2 steps pause
as `awaiting_approval` and never auto-approve.
"""
from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import relationship

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ScheduledRoutine(Base):
    __tablename__ = "scheduled_routines"

    id = Column(Integer, primary_key=True, index=True)
    routine_id = Column(
        Integer,
        ForeignKey("routines.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    label = Column(String(80), nullable=False)
    # daily | weekdays | interval
    schedule_type = Column(String(16), nullable=False, index=True)
    # "HH:MM" (24-hour local time) for daily / weekdays; NULL for interval.
    time_of_day = Column(String(5), nullable=True)
    # Minutes between runs (>= 1) for interval; NULL for daily / weekdays.
    interval_minutes = Column(Integer, nullable=True)
    enabled = Column(Boolean, nullable=False, default=True, index=True)
    last_run_at = Column(DateTime, nullable=True)
    next_run_at = Column(DateTime, nullable=True, index=True)
    # pending | success | awaiting_approval | error
    last_status = Column(String(24), nullable=False, default="pending")
    last_error = Column(Text, nullable=True)
    created_at = Column(DateTime, default=_utcnow, nullable=False)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow, nullable=False)

    routine = relationship("Routine")
