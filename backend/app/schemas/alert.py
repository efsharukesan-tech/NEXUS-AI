"""Request/response schemas for Proactive System Alerts & Watchdog (Phase 6 Step 2)."""
from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

AlertMetric = Literal["cpu_percent", "memory_percent", "disk_percent", "battery_percent"]
AlertOperator = Literal[">=", "<="]
AlertSeverity = Literal["warning", "critical"]


class AlertRuleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    metric: AlertMetric
    operator: AlertOperator
    threshold: float
    severity: AlertSeverity
    cooldown_minutes: int
    desktop_notify: bool
    enabled: bool
    last_triggered_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


class AlertRuleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    threshold: Optional[float] = Field(default=None, ge=1.0, le=100.0)
    cooldown_minutes: Optional[int] = Field(default=None, ge=1, le=1440)
    severity: Optional[AlertSeverity] = None
    desktop_notify: Optional[bool] = None
    enabled: Optional[bool] = None


class AlertEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    rule_id: Optional[int] = None
    metric: AlertMetric
    observed_value: float
    threshold: float
    severity: AlertSeverity
    message: str
    notified_desktop: bool
    acknowledged: bool
    acknowledged_at: Optional[datetime] = None
    created_at: datetime


class AlertEventsOut(BaseModel):
    events: List[AlertEventOut] = Field(default_factory=list)
    unacknowledged_count: int = 0


class AcknowledgeAllOut(BaseModel):
    acknowledged_count: int


class MetricsSnapshotOut(BaseModel):
    cpu_percent: float
    memory_percent: float
    disk_percent: float
    battery_percent: Optional[float] = None
    battery_plugged: Optional[bool] = None


class CheckNowOut(BaseModel):
    snapshot: MetricsSnapshotOut
    new_alerts: List[AlertEventOut] = Field(default_factory=list)
    unacknowledged_count: int = 0
