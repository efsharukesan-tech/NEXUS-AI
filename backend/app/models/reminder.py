"""Smart Reminders table (Phase 7 Step 1).

Additive, non-destructive SQLite table storing one-time and recurring
(`daily`, `weekdays`) user reminders. Firing reuses the existing Windows toast
helper from `watchdog_service.py` with duplicate-fire protection.
"""
from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Integer, String, Text

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Reminder(Base):
    __tablename__ = "reminders"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String(200), nullable=False)
    notes = Column(Text, nullable=True)
    due_at = Column(DateTime, nullable=False, index=True)
    # none | daily | weekdays
    repeat = Column(String(16), nullable=False, default="none")
    # pending | fired | done | snoozed
    status = Column(String(16), nullable=False, default="pending", index=True)
    notified_desktop = Column(Boolean, nullable=False, default=False)
    fired_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=_utcnow, nullable=False)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow, nullable=False)
