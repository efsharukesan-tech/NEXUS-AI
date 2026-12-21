"""Event-Driven Trigger Chains tables (Phase 7 Step 3).

Two additive, non-destructive SQLite tables:
- `trigger_chains`: declarative "When X Happens -> Do Y" automation chains.
- `trigger_executions`: audit log of every evaluation, skip, block, or action result.

Starter templates are seeded with `enabled=False` so nothing fires unexpectedly.
"""
from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import relationship

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TriggerChain(Base):
    __tablename__ = "trigger_chains"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(120), nullable=False)
    description = Column(String(300), nullable=False, default="")
    # watchdog.alert_triggered | organizer.folder_threshold | reminder.due
    event_type = Column(String(48), nullable=False, index=True)
    condition_json = Column(Text, nullable=False, default="{}")
    # run_routine | create_organizer_preview | create_reminder | capture_process_snapshot | notify_desktop
    action_type = Column(String(48), nullable=False)
    action_config_json = Column(Text, nullable=False, default="{}")
    cooldown_minutes = Column(Integer, nullable=False, default=30)
    enabled = Column(Boolean, nullable=False, default=False, index=True)
    last_triggered_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=_utcnow, nullable=False)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow, nullable=False)

    executions = relationship(
        "TriggerExecution",
        back_populates="chain",
        cascade="all, delete-orphan",
        order_by="TriggerExecution.id.desc()",
    )


class TriggerExecution(Base):
    __tablename__ = "trigger_executions"

    id = Column(Integer, primary_key=True, index=True)
    chain_id = Column(
        Integer,
        ForeignKey("trigger_chains.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    event_type = Column(String(48), nullable=False, index=True)
    event_payload_json = Column(Text, nullable=False, default="{}")
    action_type = Column(String(48), nullable=False)
    # executed | awaiting_approval | skipped_cooldown | skipped_guard | blocked | error
    status = Column(String(24), nullable=False, index=True)
    result_json = Column(Text, nullable=False, default="{}")
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime, default=_utcnow, nullable=False, index=True)

    chain = relationship("TriggerChain", back_populates="executions")
