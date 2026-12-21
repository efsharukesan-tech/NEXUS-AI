"""Request/response shapes for LAN Mobile Remote Control (Phase 5 Step 3)."""
from datetime import datetime
from typing import Any, List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.routes.agent_routes import PendingActionOut, PlanStepOut, ToolRunOut
from app.schemas.alert import AlertEventOut
from app.schemas.capture import CaptureCreate, CaptureOut
from app.schemas.reminder import ReminderOut
from app.schemas.routine import RoutineOut


class RemoteInfoOut(BaseModel):
    enabled: bool = True
    lan_ip: str
    mobile_url: str
    active_sessions: int


class PairStartOut(BaseModel):
    code: str
    expires_at: datetime
    expires_in_seconds: int
    mobile_url: str


class PairVerifyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")
    device_name: str = Field(min_length=1, max_length=80)

    @field_validator("device_name")
    @classmethod
    def clean_device_name(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("Device name cannot be empty")
        return v


class PairVerifyOut(BaseModel):
    token: str
    session_id: int
    device_name: str
    expires_at: datetime


class RemoteSessionOut(BaseModel):
    id: int
    device_name: str
    ip_address: str
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    is_active: bool


class RevokeAllOut(BaseModel):
    revoked_count: int


class PendingOrganizerPreviewOut(BaseModel):
    id: int
    source_dir: str
    planned_count: int
    created_at: Optional[datetime] = None


class RemoteOrganizerApplyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirm: bool = False


class RemoteStatusOut(BaseModel):
    app: str
    version: str
    backend: str
    database: str
    os: str
    cpu_percent: float
    memory_percent: float
    disk_percent: float
    battery_percent: Optional[float] = None
    battery_plugged: Optional[bool] = None
    uptime_seconds: int
    device_name: str
    routines: List[RoutineOut] = Field(default_factory=list)
    unacknowledged_alerts_count: int = 0
    active_alerts: List[AlertEventOut] = Field(default_factory=list)
    due_reminders_count: int = 0
    upcoming_reminders: List[ReminderOut] = Field(default_factory=list)
    pending_organizer_previews: List[PendingOrganizerPreviewOut] = Field(default_factory=list)
    captures_count: int = 0
    recent_captures: List[CaptureOut] = Field(default_factory=list)


class RemoteCaptureIn(CaptureCreate):
    """Quick Capture payload from the paired mobile companion (same limits)."""


class RemoteChatIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=2000)

    @field_validator("message")
    @classmethod
    def not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Message cannot be empty")
        return v


class RemoteChatOut(BaseModel):
    status: str
    reply: str
    requires_confirmation: bool = False
    pending_action: Optional[PendingActionOut] = None
    tool_runs: List[ToolRunOut] = Field(default_factory=list)
    plan: List[PlanStepOut] = Field(default_factory=list)
    model: Optional[str] = None
    source: str = "remote"


class RemoteConfirmIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmation_id: str = Field(min_length=8, max_length=64)
    confirmed: bool


class RemoteConfirmOut(BaseModel):
    status: str
    message: str
    tool_run: Optional[ToolRunOut] = None
    plan: List[PlanStepOut] = Field(default_factory=list)
    pending_action: Optional[PendingActionOut] = None
    requires_confirmation: bool = False
    source: str = "remote"
