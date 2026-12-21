"""Request/response schemas for Automated Routine Scheduler (Phase 6 Step 1)."""
import re
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.routine import RoutineExecutionOut

ScheduleType = Literal["daily", "weekdays", "interval"]
ScheduleStatus = Literal["pending", "success", "awaiting_approval", "error"]

_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def validate_time_of_day(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    v = value.strip()
    if not _TIME_RE.match(v):
        raise ValueError("time_of_day must be in 24-hour HH:MM format (e.g. 09:30).")
    return v


class ScheduleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    routine_id: int = Field(gt=0)
    label: Optional[str] = Field(default=None, max_length=80)
    schedule_type: ScheduleType
    time_of_day: Optional[str] = None
    interval_minutes: Optional[int] = Field(default=None, ge=1, le=10080)
    enabled: bool = True

    @field_validator("label")
    @classmethod
    def clean_label(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        v = " ".join(v.split())
        return v or None

    @field_validator("time_of_day")
    @classmethod
    def check_time(cls, v: Optional[str]) -> Optional[str]:
        return validate_time_of_day(v)

    @model_validator(mode="after")
    def check_type_fields(self) -> "ScheduleCreate":
        if self.schedule_type in ("daily", "weekdays"):
            if not self.time_of_day:
                raise ValueError(f"time_of_day (HH:MM) is required for '{self.schedule_type}' schedules.")
            self.interval_minutes = None
        else:
            if self.interval_minutes is None or self.interval_minutes < 1:
                raise ValueError("interval_minutes (>= 1) is required for 'interval' schedules.")
            self.time_of_day = None
        return self


class ScheduleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: Optional[str] = Field(default=None, min_length=1, max_length=80)
    schedule_type: Optional[ScheduleType] = None
    time_of_day: Optional[str] = None
    interval_minutes: Optional[int] = Field(default=None, ge=1, le=10080)
    enabled: Optional[bool] = None

    @field_validator("label")
    @classmethod
    def clean_label(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        v = " ".join(v.split())
        if not v:
            raise ValueError("Label cannot be empty.")
        return v

    @field_validator("time_of_day")
    @classmethod
    def check_time(cls, v: Optional[str]) -> Optional[str]:
        return validate_time_of_day(v)


class ScheduleOut(BaseModel):
    id: int
    routine_id: int
    routine_name: str
    routine_level: str = "LEVEL_1_SAFE"
    label: str
    schedule_type: ScheduleType
    time_of_day: Optional[str] = None
    interval_minutes: Optional[int] = None
    enabled: bool
    last_run_at: Optional[datetime] = None
    next_run_at: Optional[datetime] = None
    last_status: ScheduleStatus
    last_error: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class ScheduleRunOut(BaseModel):
    schedule: ScheduleOut
    execution: Optional[RoutineExecutionOut] = None
