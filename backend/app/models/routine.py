"""Smart routines ("1-click modes") for Phase 4 Step 3.

A routine is only a stored list of real tool calls. It is not an executor and it
never grants permissions: every step still goes through `execute_action`, exactly
like a normal agent request.
"""
from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Integer, String, Text

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Routine(Base):
    __tablename__ = "routines"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(60), nullable=False)
    # Casefolded name: a hard, database-level guarantee that `run_routine`
    # can never be ambiguous ("Focus mode" and "focus MODE" are the same name).
    name_key = Column(String(60), nullable=False, unique=True, index=True)
    description = Column(String(300), nullable=False, default="")
    icon = Column(String(32), nullable=False, default="sparkles")
    category = Column(String(32), nullable=False, default="general")
    steps_json = Column(Text, nullable=False, default="[]")
    is_builtin = Column(Boolean, nullable=False, default=False, index=True)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)
