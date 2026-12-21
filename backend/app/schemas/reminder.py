"""Request/response schemas for Smart Reminders & Daily Briefing (Phase 7 Step 1)."""
from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.schedule import ScheduleOut

ReminderRepeat = Literal["none", "daily", "weekdays"]
ReminderStatus = Literal["pending", "fired", "done", "snoozed"]


class ReminderCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200)
    notes: Optional[str] = Field(default=None, max_length=1000)
    due_at: str = Field(min_length=1, max_length=64)
    repeat: ReminderRepeat = "none"

    @field_validator("title")
    @classmethod
    def clean_title(cls, v: str) -> str:
        v = " ".join(v.split())
        if not v:
            raise ValueError("Title cannot be empty.")
        return v

    @field_validator("notes")
    @classmethod
    def clean_notes(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        v = v.strip()
        return v or None


class ReminderUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    notes: Optional[str] = Field(default=None, max_length=1000)
    due_at: Optional[str] = Field(default=None, min_length=1, max_length=64)
    repeat: Optional[ReminderRepeat] = None

    @field_validator("title")
    @classmethod
    def clean_title(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        v = " ".join(v.split())
        if not v:
            raise ValueError("Title cannot be empty.")
        return v

    @field_validator("notes")
    @classmethod
    def clean_notes(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        v = v.strip()
        return v or None


class ReminderSnoozeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    minutes: int = Field(default=15, ge=1, le=1440)


class ReminderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    notes: Optional[str] = None
    due_at: datetime
    repeat: ReminderRepeat
    status: ReminderStatus
    notified_desktop: bool
    fired_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


class RemindersListOut(BaseModel):
    reminders: List[ReminderOut] = Field(default_factory=list)
    due_count: int = 0


class BriefingTaskOut(BaseModel):
    id: int
    title: str
    completed: bool
    created_at: Optional[datetime] = None


class BriefingOut(BaseModel):
    greeting: str
    generated_at: datetime
    pending_tasks_count: int
    pending_tasks: List[BriefingTaskOut] = Field(default_factory=list)
    next_schedule: Optional[ScheduleOut] = None
    today_schedules: List[ScheduleOut] = Field(default_factory=list)
    due_reminders_count: int
    overdue_reminders: List[ReminderOut] = Field(default_factory=list)
    today_reminders: List[ReminderOut] = Field(default_factory=list)
    unacknowledged_alerts_count: int
