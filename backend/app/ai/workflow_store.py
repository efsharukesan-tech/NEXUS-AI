"""SQLAlchemy-backed durable persistence for the Phase 4 Step 2 workflow.

Why not LangGraph's own SqliteSaver: a single-use approval must be claimed
atomically in the same database (and session) that serves the API, and a node must
never be replayed after a crash. Those two guarantees need a conditional UPDATE
plus execution receipts, which is what this module provides.
"""
import json
import logging
import time
from datetime import datetime, timezone
from typing import List, Optional, Tuple

from sqlalchemy import inspect, or_, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.agent_workflow import AgentWorkflow, AgentWorkflowStep

log = logging.getLogger("nexus.workflow")

PENDING_TTL_SECONDS = 300


class WorkflowNotFound(Exception):
    """No live approval / workflow with that id (unknown, used or cleared)."""


class WorkflowExpired(Exception):
    """The approval existed but its time window has passed."""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def ensure_schema(bind) -> None:
    """Create the workflow tables and add the Phase 4 Step 3 routine columns.

    Idempotent and non-destructive, in the same style as `conversation_store`:
    an older database is upgraded in place, with every existing row and pending
    approval preserved. No process-level cache, so a fresh engine always works.
    """
    AgentWorkflow.__table__.create(bind=bind, checkfirst=True)
    AgentWorkflowStep.__table__.create(bind=bind, checkfirst=True)
    columns = {c["name"] for c in inspect(bind).get_columns(AgentWorkflow.__tablename__)}
    with bind.begin() as conn:
        if "routine_id" not in columns:
            conn.execute(text("ALTER TABLE agent_workflows ADD COLUMN routine_id INTEGER"))
        if "routine_name" not in columns:
            conn.execute(text("ALTER TABLE agent_workflows ADD COLUMN routine_name VARCHAR(60)"))


def _ensure_tables(bind) -> None:
    ensure_schema(bind)


class WorkflowStore:
    """One instance per request/session. `clock` and `ttl` are taken from the
    legacy PendingStore so existing tests can inject a fake clock."""

    def __init__(self, db: Session, clock=time.time, ttl: int = PENDING_TTL_SECONDS):
        self.db = db
        self.clock = clock
        self.ttl = ttl
        _ensure_tables(db.get_bind())

    # ---------- basic clock ----------
    def now(self) -> float:
        return float(self.clock())

    # ---------- checkpoint read/write ----------
    def save(self, state: dict) -> None:
        execution_id = state["execution_id"]
        row = self.db.get(AgentWorkflow, execution_id)
        if row is None:
            row = AgentWorkflow(execution_id=execution_id, thread_id=state.get("thread_id") or execution_id,
                                conversation_id=state.get("conversation_id") or "default",
                                status="running", state_json="{}")
            self.db.add(row)
        status = state.get("status") or "running"
        pending = state.get("pending_approval") if status == "awaiting_approval" else None
        row.thread_id = state.get("thread_id") or execution_id
        row.conversation_id = state.get("conversation_id") or "default"
        row.status = status
        row.routine_id = state.get("routine_id")
        row.routine_name = state.get("routine_name")
        row.state_json = json.dumps(state, default=str)
        row.pending_confirmation_id = pending.get("confirmation_id") if pending else None
        row.pending_signature = pending.get("signature") if pending else None
        row.approval_expires_at = (self.now() + self.ttl) if pending else None
        row.updated_at = _utcnow()
        self.db.commit()

    def load(self, execution_id: str) -> dict:
        row = self.db.get(AgentWorkflow, execution_id)
        if row is None:
            raise WorkflowNotFound()
        return json.loads(row.state_json)

    def delete(self, execution_id: str) -> None:
        row = self.db.get(AgentWorkflow, execution_id)
        if row is not None:
            self.db.delete(row)
            self.db.commit()

    def find_by_confirmation(self, confirmation_id: str) -> Optional[AgentWorkflow]:
        return self.db.scalars(
            select(AgentWorkflow).where(AgentWorkflow.pending_confirmation_id == confirmation_id)
        ).first()

    # ---------- approval lifecycle ----------
    def claim(self, confirmation_id: str) -> Tuple[AgentWorkflow, dict]:
        """Atomically consume a pending approval. Only one caller can win."""
        row = self.find_by_confirmation(confirmation_id)
        if row is None or row.status != "awaiting_approval":
            raise WorkflowNotFound()
        if row.approval_expires_at is not None and self.now() > row.approval_expires_at:
            row.status = "expired"
            row.pending_confirmation_id = None
            row.pending_signature = None
            row.approval_expires_at = None
            row.updated_at = _utcnow()
            self.db.commit()
            raise WorkflowExpired()

        result = self.db.execute(
            update(AgentWorkflow)
            .where(
                AgentWorkflow.execution_id == row.execution_id,
                AgentWorkflow.status == "awaiting_approval",
                AgentWorkflow.pending_confirmation_id == confirmation_id,
                or_(AgentWorkflow.approval_expires_at.is_(None),
                    AgentWorkflow.approval_expires_at >= self.now()),
            )
            .values(status="processing", pending_confirmation_id=None,
                    pending_signature=None, approval_expires_at=None, updated_at=_utcnow())
        )
        self.db.commit()
        if result.rowcount != 1:
            raise WorkflowNotFound()
        self.db.refresh(row)
        return row, json.loads(row.state_json)

    def approval_alive(self, confirmation_id: Optional[str]) -> bool:
        """True while this approval can still be used. Also reaps crashed claims."""
        if not confirmation_id:
            return False
        row = self.find_by_confirmation(confirmation_id)
        if row is None:
            return False
        if row.status == "processing":
            # The process died between claiming and finishing; it must not be reused.
            row.status = "expired"
            row.pending_confirmation_id = None
            row.pending_signature = None
            row.approval_expires_at = None
            row.updated_at = _utcnow()
            self.db.commit()
            return False
        if row.status != "awaiting_approval":
            return False
        if row.approval_expires_at is not None and self.now() > row.approval_expires_at:
            row.status = "expired"
            row.pending_confirmation_id = None
            row.pending_signature = None
            row.approval_expires_at = None
            row.updated_at = _utcnow()
            self.db.commit()
            return False
        return True

    def invalidate_conversation(self, conversation_id: str) -> int:
        """Clear Chat must make every approval of that chat unusable."""
        result = self.db.execute(
            update(AgentWorkflow)
            .where(
                AgentWorkflow.conversation_id == conversation_id,
                AgentWorkflow.status.in_(("awaiting_approval", "processing", "running")),
            )
            .values(status="cancelled", pending_confirmation_id=None,
                    pending_signature=None, approval_expires_at=None, updated_at=_utcnow())
        )
        self.db.commit()
        return int(result.rowcount or 0)

    # ---------- execution receipts ----------
    def begin_step(self, execution_id: str, step_index: int, action: str, signature: str) -> bool:
        """False means this step already started, so it must not run again."""
        existing = self.db.scalars(
            select(AgentWorkflowStep).where(
                AgentWorkflowStep.execution_id == execution_id,
                AgentWorkflowStep.step_index == step_index,
            )
        ).first()
        if existing is not None:
            return False
        self.db.add(AgentWorkflowStep(execution_id=execution_id, step_index=step_index,
                                      action=action, signature=signature, status="started"))
        try:
            self.db.commit()
            return True
        except IntegrityError:
            self.db.rollback()
            return False

    def finish_step(self, execution_id: str, step_index: int, status: str) -> None:
        self.db.execute(
            update(AgentWorkflowStep)
            .where(AgentWorkflowStep.execution_id == execution_id,
                   AgentWorkflowStep.step_index == step_index)
            .values(status=status, updated_at=_utcnow())
        )
        self.db.commit()

    def receipts(self, execution_id: str) -> List[AgentWorkflowStep]:
        return list(self.db.scalars(
            select(AgentWorkflowStep).where(AgentWorkflowStep.execution_id == execution_id)
            .order_by(AgentWorkflowStep.step_index)
        ).all())
