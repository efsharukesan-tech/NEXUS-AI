"""Request/response schemas for Event-Driven Trigger Chains (Phase 7 Step 3)."""
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

TriggerEventType = Literal[
    "watchdog.alert_triggered",
    "organizer.folder_threshold",
    "reminder.due",
]
TriggerActionType = Literal[
    "run_routine",
    "create_organizer_preview",
    "create_reminder",
    "capture_process_snapshot",
    "notify_desktop",
]
TriggerExecutionStatus = Literal[
    "executed",
    "awaiting_approval",
    "skipped_cooldown",
    "skipped_guard",
    "blocked",
    "error",
]


class TriggerCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=2, max_length=120)
    description: str = Field(default="", max_length=300)
    event_type: TriggerEventType
    condition: Dict[str, Any] = Field(default_factory=dict)
    action_type: TriggerActionType
    action_config: Dict[str, Any] = Field(default_factory=dict)
    cooldown_minutes: int = Field(default=30, ge=1, le=10080)
    enabled: bool = False

    @field_validator("name")
    @classmethod
    def clean_name(cls, v: str) -> str:
        v = " ".join(v.split())
        if len(v) < 2:
            raise ValueError("Name must be at least 2 characters.")
        return v

    @field_validator("description")
    @classmethod
    def clean_desc(cls, v: str) -> str:
        return " ".join(v.split())


class TriggerUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Optional[str] = Field(default=None, min_length=2, max_length=120)
    description: Optional[str] = Field(default=None, max_length=300)
    condition: Optional[Dict[str, Any]] = None
    action_config: Optional[Dict[str, Any]] = None
    cooldown_minutes: Optional[int] = Field(default=None, ge=1, le=10080)
    enabled: Optional[bool] = None

    @field_validator("name")
    @classmethod
    def clean_name(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        v = " ".join(v.split())
        if len(v) < 2:
            raise ValueError("Name must be at least 2 characters.")
        return v


class TriggerExecutionOut(BaseModel):
    id: int
    chain_id: int
    chain_name: Optional[str] = None
    event_type: str
    event_payload: Dict[str, Any] = Field(default_factory=dict)
    action_type: str
    status: TriggerExecutionStatus
    result: Dict[str, Any] = Field(default_factory=dict)
    error_message: Optional[str] = None
    created_at: datetime


class TriggerOut(BaseModel):
    id: int
    name: str
    description: str
    event_type: TriggerEventType
    condition: Dict[str, Any] = Field(default_factory=dict)
    action_type: TriggerActionType
    action_config: Dict[str, Any] = Field(default_factory=dict)
    cooldown_minutes: int
    enabled: bool
    last_triggered_at: Optional[datetime] = None
    latest_execution: Optional[TriggerExecutionOut] = None
    created_at: datetime
    updated_at: datetime


class TriggerTestFireIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    payload: Dict[str, Any] = Field(default_factory=dict)
    dry_run: bool = True
    confirm: bool = False


class TriggerTestFireOut(BaseModel):
    chain_id: int
    dry_run: bool
    matched: bool
    action_type: str
    planned_action: Dict[str, Any] = Field(default_factory=dict)
    execution: Optional[TriggerExecutionOut] = None
    message: str


class EvaluateFoldersOut(BaseModel):
    checked_chains: int
    triggered_executions: List[TriggerExecutionOut] = Field(default_factory=list)
