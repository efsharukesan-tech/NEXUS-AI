"""Proactive System Alerts & Watchdog tables (Phase 6 Step 2).

Two additive, non-destructive SQLite tables:
- `alert_rules`: configurable threshold rules (CPU, memory, disk, battery).
- `alert_events`: recorded alert firings with acknowledgment tracking.
"""
from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import relationship

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class AlertRule(Base):
    __tablename__ = "alert_rules"

    id = Column(Integer, primary_key=True, index=True)
    # cpu_percent | memory_percent | disk_percent | battery_percent
    metric = Column(String(32), nullable=False, index=True)
    # ">=" | "<="
    operator = Column(String(4), nullable=False)
    threshold = Column(Float, nullable=False)
    # warning | critical
    severity = Column(String(16), nullable=False, default="warning")
    cooldown_minutes = Column(Integer, nullable=False, default=15)
    desktop_notify = Column(Boolean, nullable=False, default=True)
    enabled = Column(Boolean, nullable=False, default=True, index=True)
    last_triggered_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=_utcnow, nullable=False)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow, nullable=False)

    events = relationship("AlertEvent", back_populates="rule")


class AlertEvent(Base):
    __tablename__ = "alert_events"

    id = Column(Integer, primary_key=True, index=True)
    rule_id = Column(
        Integer,
        ForeignKey("alert_rules.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    metric = Column(String(32), nullable=False, index=True)
    observed_value = Column(Float, nullable=False)
    threshold = Column(Float, nullable=False)
    severity = Column(String(16), nullable=False, default="warning")
    message = Column(Text, nullable=False)
    notified_desktop = Column(Boolean, nullable=False, default=False)
    acknowledged = Column(Boolean, nullable=False, default=False, index=True)
    acknowledged_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=_utcnow, nullable=False, index=True)

    rule = relationship("AlertRule", back_populates="events")
