"""Durable workflow checkpoint + execution receipts (Phase 4 Step 2).

The checkpoint is a JSON snapshot of the LangGraph workflow state. It lives in the
existing SQLite database through the existing SQLAlchemy engine, so there is no
second database and no extra service to run.
"""
from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Float, Integer, String, Text, UniqueConstraint

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class AgentWorkflow(Base):
    __tablename__ = "agent_workflows"

    execution_id = Column(String(64), primary_key=True)
    thread_id = Column(String(64), nullable=False, index=True)
    conversation_id = Column(String(64), nullable=False, index=True, default="default")
    # running | awaiting_approval | processing | completed | reply | blocked | error | cancelled | expired
    status = Column(String(30), nullable=False, index=True, default="running")
    state_json = Column(Text, nullable=False)
    # Phase 4 Step 3: set when this execution was started by a routine.
    routine_id = Column(Integer, nullable=True, index=True)
    routine_name = Column(String(60), nullable=True)
    # Phase 5 Step 1: observability telemetry (chat | routine | replay).
    source = Column(String(16), nullable=False, default="chat")
    replayed_from_execution_id = Column(String(64), nullable=True)
    duration_ms = Column(Integer, nullable=True)
    error_message = Column(Text, nullable=True)
    pending_confirmation_id = Column(String(64), nullable=True, unique=True, index=True)
    pending_signature = Column(String(64), nullable=True)
    approval_expires_at = Column(Float, nullable=True)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)


class AgentWorkflowStep(Base):
    """Execution receipt. Written before a tool runs, so a crash can never cause
    the same step to be executed twice."""

    __tablename__ = "agent_workflow_steps"
    __table_args__ = (UniqueConstraint("execution_id", "step_index", name="uq_workflow_step"),)

    id = Column(Integer, primary_key=True, index=True)
    execution_id = Column(String(64), nullable=False, index=True)
    step_index = Column(Integer, nullable=False)
    action = Column(String(100), nullable=False)
    signature = Column(String(64), nullable=False)
    status = Column(String(20), nullable=False, default="started")  # started | success | failed | paused_for_approval | cancelled | blocked
    # Phase 5 Step 1 observability telemetry. `status` above stays the legacy
    # execution-receipt status; these fields carry normalized observability data.
    telemetry_status = Column(String(24), nullable=True)  # completed | failed | paused_for_approval | cancelled | blocked | running
    duration_ms = Column(Integer, nullable=True)
    permission_level = Column(Integer, nullable=True)  # 1 | 2 | 3
    approval_required = Column(Boolean, nullable=False, default=False)
    approval_granted = Column(Boolean, nullable=False, default=False)
    approval_rejected = Column(Boolean, nullable=False, default=False)
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)
