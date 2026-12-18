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
    """Create the workflow tables and add Phase 4/5 telemetry columns safely.

    Idempotent and non-destructive, in the same style as `conversation_store`:
    an older database is upgraded in place, with every existing row and pending
    approval preserved. No process-level cache, so a fresh engine always works.
    """
    AgentWorkflow.__table__.create(bind=bind, checkfirst=True)
    AgentWorkflowStep.__table__.create(bind=bind, checkfirst=True)
    workflow_columns = {
        c["name"] for c in inspect(bind).get_columns(AgentWorkflow.__tablename__)
    }
    step_columns = {
        c["name"] for c in inspect(bind).get_columns(AgentWorkflowStep.__tablename__)
    }
    with bind.begin() as conn:
        for name, ddl in (
            ("routine_id", "INTEGER"),
            ("routine_name", "VARCHAR(60)"),
            ("source", "VARCHAR(16) NOT NULL DEFAULT 'chat'"),
            ("replayed_from_execution_id", "VARCHAR(64)"),
            ("duration_ms", "INTEGER"),
            ("error_message", "TEXT"),
        ):
            if name not in workflow_columns:
                conn.execute(text(f"ALTER TABLE agent_workflows ADD COLUMN {name} {ddl}"))
        for name, ddl in (
            ("telemetry_status", "VARCHAR(24)"),
            ("duration_ms", "INTEGER"),
            ("permission_level", "INTEGER"),
            ("approval_required", "BOOLEAN NOT NULL DEFAULT 0"),
            ("approval_granted", "BOOLEAN NOT NULL DEFAULT 0"),
            ("approval_rejected", "BOOLEAN NOT NULL DEFAULT 0"),
            ("error_message", "TEXT"),
        ):
            if name not in step_columns:
                conn.execute(text(f"ALTER TABLE agent_workflow_steps ADD COLUMN {name} {ddl}"))
        # Existing routine executions predate the source column.
        conn.execute(text(
            "UPDATE agent_workflows SET source = 'routine' "
            "WHERE routine_id IS NOT NULL AND (source IS NULL OR source = 'chat')"
        ))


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
    @staticmethod
    def _workflow_error(state: dict) -> Optional[str]:
        error = state.get("execution_error")
        if error:
            return str(error)[:2000]
        if state.get("status") in ("error", "failed", "partial", "blocked"):
            for run in state.get("runs") or []:
                if run.get("status") in ("failed", "blocked", "invalid_arguments"):
                    message = str(run.get("message") or "").strip()
                    if message:
                        return message[:2000]
                    break
        return None

    def save(self, state: dict) -> None:
        execution_id = state["execution_id"]
        row = self.db.get(AgentWorkflow, execution_id)
        if row is None:
            row = AgentWorkflow(execution_id=execution_id, thread_id=state.get("thread_id") or execution_id,
                                conversation_id=state.get("conversation_id") or "default",
                                source=str(state.get("source") or "chat"),
                                status="running", state_json="{}")
            self.db.add(row)
        status = state.get("status") or "running"
        pending = state.get("pending_approval") if status == "awaiting_approval" else None
        row.thread_id = state.get("thread_id") or execution_id
        row.conversation_id = state.get("conversation_id") or "default"
        row.status = status
        row.source = str(state.get("source") or row.source or "chat")
        row.replayed_from_execution_id = state.get("replayed_from_execution_id")
        row.routine_id = state.get("routine_id")
        row.routine_name = state.get("routine_name")
        try:
            started_at = float(state.get("started_at"))
            row.duration_ms = max(0, int(round((self.now() - started_at) * 1000)))
        except (TypeError, ValueError):
            row.duration_ms = row.duration_ms or 0
        row.error_message = self._workflow_error(state)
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

    def _mark_paused_cancelled(self, execution_id: str, *, rejected: bool = True) -> None:
        """Keeps step telemetry consistent when a pending approval can no longer be used."""
        self.db.execute(
            update(AgentWorkflowStep)
            .where(AgentWorkflowStep.execution_id == execution_id,
                   AgentWorkflowStep.status == "paused_for_approval")
            .values(status="cancelled", telemetry_status="cancelled",
                    approval_rejected=bool(rejected), updated_at=_utcnow())
        )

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
            self._mark_paused_cancelled(row.execution_id)
            self.db.execute(
                update(AgentWorkflowStep)
                .where(AgentWorkflowStep.execution_id == row.execution_id,
                       AgentWorkflowStep.telemetry_status == "paused_for_approval")
                .values(telemetry_status="cancelled", updated_at=_utcnow())
            )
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
            self._mark_paused_cancelled(row.execution_id)
            self.db.execute(
                update(AgentWorkflowStep)
                .where(AgentWorkflowStep.execution_id == row.execution_id,
                       AgentWorkflowStep.telemetry_status == "paused_for_approval")
                .values(telemetry_status="cancelled", updated_at=_utcnow())
            )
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
            self._mark_paused_cancelled(row.execution_id)
            self.db.execute(
                update(AgentWorkflowStep)
                .where(AgentWorkflowStep.execution_id == row.execution_id,
                       AgentWorkflowStep.telemetry_status == "paused_for_approval")
                .values(telemetry_status="cancelled", updated_at=_utcnow())
            )
            self.db.commit()
            return False
        return True

    def invalidate_conversation(self, conversation_id: str) -> int:
        """Clear Chat must make every approval of that chat unusable."""
        affected = list(self.db.scalars(
            select(AgentWorkflow).where(
                AgentWorkflow.conversation_id == conversation_id,
                AgentWorkflow.status.in_(("awaiting_approval", "processing", "running")),
            )
        ).all())
        for item in affected:
            self._mark_paused_cancelled(item.execution_id)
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

    # ---------- execution receipts + telemetry ----------
    def begin_step(self, execution_id: str, step_index: int, action: str, signature: str,
                   *, approval_granted: bool = False) -> bool:
        """False means this step already started, so it must not run again.

        A step paused for approval has a telemetry row but was never executed; it
        may be claimed once (only when the exact action/signature matches) after
        the user approves. Any other existing row remains a hard duplicate guard.
        """
        existing = self.db.scalars(
            select(AgentWorkflowStep).where(
                AgentWorkflowStep.execution_id == execution_id,
                AgentWorkflowStep.step_index == step_index,
            )
        ).first()
        if existing is not None:
            if (existing.status == "paused_for_approval"
                    and existing.action == action
                    and existing.signature == signature):
                existing.status = "started"
                existing.telemetry_status = "running"
                existing.error_message = None
                if approval_granted:
                    existing.approval_granted = True
                existing.updated_at = _utcnow()
                self.db.commit()
                return True
            return False
        self.db.add(AgentWorkflowStep(
            execution_id=execution_id, step_index=step_index, action=action,
            signature=signature, status="started", telemetry_status="running",
            approval_required=bool(approval_granted),
            approval_granted=bool(approval_granted),
            approval_rejected=False,
        ))
        try:
            self.db.commit()
            return True
        except IntegrityError:
            self.db.rollback()
            return False

    def finish_step(self, execution_id: str, step_index: int, status: str, *,
                    duration_ms: Optional[int] = None,
                    permission_level: Optional[int] = None,
                    error_message: Optional[str] = None,
                    approval_granted: Optional[bool] = None,
                    approval_rejected: Optional[bool] = None) -> None:
        outcome = {
            "success": "completed",
            "failed": "failed",
            "invalid_arguments": "failed",
            "blocked": "blocked",
            "confirmation_required": "blocked",
            "cancelled": "cancelled",
        }.get(status)
        values = {"status": status, "updated_at": _utcnow()}
        if outcome:
            values["telemetry_status"] = outcome
        if duration_ms is not None:
            values["duration_ms"] = max(0, int(duration_ms))
        if permission_level is not None:
            values["permission_level"] = int(permission_level)
        if error_message is not None:
            values["error_message"] = str(error_message)[:2000]
        if approval_granted is not None:
            values["approval_granted"] = bool(approval_granted)
        if approval_rejected is not None:
            values["approval_rejected"] = bool(approval_rejected)
        self.db.execute(
            update(AgentWorkflowStep)
            .where(AgentWorkflowStep.execution_id == execution_id,
                   AgentWorkflowStep.step_index == step_index)
            .values(**values)
        )
        self.db.commit()

    def record_pause(self, execution_id: str, step_index: int, action: str, signature: str,
                     permission_level: Optional[int], duration_ms: int) -> None:
        """Record a Level 2 step waiting for approval (never executed yet)."""
        existing = self.db.scalars(
            select(AgentWorkflowStep).where(
                AgentWorkflowStep.execution_id == execution_id,
                AgentWorkflowStep.step_index == step_index,
            )
        ).first()
        values = {
            "action": action, "signature": signature,
            "status": "paused_for_approval", "telemetry_status": "paused_for_approval",
            "permission_level": int(permission_level) if permission_level is not None else 2,
            "duration_ms": max(0, int(duration_ms)),
            "approval_required": True, "approval_granted": False,
            "approval_rejected": False, "error_message": None,
            "updated_at": _utcnow(),
        }
        if existing is None:
            self.db.add(AgentWorkflowStep(execution_id=execution_id, step_index=step_index,
                                          **values))
        else:
            for key, value in values.items():
                setattr(existing, key, value)
        self.db.commit()

    def record_blocked(self, execution_id: str, step_index: int, action: str, signature: str,
                       permission_level: Optional[int], error_message: Optional[str],
                       duration_ms: int) -> None:
        """Record a refused (Level 3 / blocked) action that never executed."""
        existing = self.db.scalars(
            select(AgentWorkflowStep).where(
                AgentWorkflowStep.execution_id == execution_id,
                AgentWorkflowStep.step_index == step_index,
            )
        ).first()
        values = {
            "action": action, "signature": signature,
            "status": "blocked", "telemetry_status": "blocked",
            "permission_level": int(permission_level) if permission_level is not None else 3,
            "duration_ms": max(0, int(duration_ms)),
            "error_message": str(error_message or "Blocked by permissions")[:2000],
            "updated_at": _utcnow(),
        }
        if existing is None:
            self.db.add(AgentWorkflowStep(
                execution_id=execution_id, step_index=step_index,
                approval_required=False, approval_granted=False, approval_rejected=False,
                **values,
            ))
        else:
            for key, value in values.items():
                setattr(existing, key, value)
        self.db.commit()

    def cancel_step(self, execution_id: str, step_index: int, action: str,
                    duration_ms: int = 0) -> None:
        """Mark a pending approval step as cancelled/rejected; it never runs."""
        existing = self.db.scalars(
            select(AgentWorkflowStep).where(
                AgentWorkflowStep.execution_id == execution_id,
                AgentWorkflowStep.step_index == step_index,
            )
        ).first()
        values = {
            "status": "cancelled", "telemetry_status": "cancelled",
            "duration_ms": max(0, int(duration_ms)),
            "approval_required": True, "approval_rejected": True,
            "error_message": None, "updated_at": _utcnow(),
        }
        if existing is None:
            self.db.add(AgentWorkflowStep(
                execution_id=execution_id, step_index=step_index, action=action,
                signature="cancelled", approval_granted=False, **values,
            ))
        else:
            for key, value in values.items():
                setattr(existing, key, value)
        self.db.commit()

    def record_failed_step(self, execution_id: str, step_index: int, action: str,
                           error_message: Optional[str], permission_level: Optional[int] = None,
                           duration_ms: int = 0) -> None:
        """Record a step that failed validation before any tool could run."""
        existing = self.db.scalars(
            select(AgentWorkflowStep).where(
                AgentWorkflowStep.execution_id == execution_id,
                AgentWorkflowStep.step_index == step_index,
            )
        ).first()
        values = {
            "action": action, "status": "failed", "telemetry_status": "failed",
            "duration_ms": max(0, int(duration_ms)),
            "permission_level": permission_level,
            "error_message": str(error_message or "Invalid step arguments")[:2000],
            "updated_at": _utcnow(),
        }
        if existing is None:
            self.db.add(AgentWorkflowStep(
                execution_id=execution_id, step_index=step_index, signature="invalid",
                approval_required=False, approval_granted=False, approval_rejected=False,
                **values,
            ))
        else:
            for key, value in values.items():
                setattr(existing, key, value)
        self.db.commit()

    def receipts(self, execution_id: str) -> List[AgentWorkflowStep]:
        return list(self.db.scalars(
            select(AgentWorkflowStep).where(AgentWorkflowStep.execution_id == execution_id)
            .order_by(AgentWorkflowStep.step_index)
        ).all())
