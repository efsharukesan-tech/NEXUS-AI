"""Request/response shapes for Smart Routines (Phase 4 Step 3).

Validation here only checks the shape of a routine. The real security check
(registered tool + valid arguments + permission level) lives in
`app.services.routine_service`, so it also runs for routines loaded from the
database and for `run_routine` calls.
"""
from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

MAX_STEPS = 12
MAX_STEP_LABEL = 80

ICON_CHOICES = ("sparkles", "code", "activity", "target", "layers",
                "terminal", "file", "browser", "clock")
CATEGORY_CHOICES = ("general", "productivity", "system", "focus")


def _clean_text(value: str) -> str:
    return " ".join(value.split())


def _validate_name(value: str) -> str:
    value = _clean_text(value)
    if len(value) < 2:
        raise ValueError("Name must be at least 2 characters")
    return value


def _validate_description(value: str) -> str:
    return _clean_text(value)


def _validate_icon(value: str) -> str:
    value = (value or "").strip().lower()
    if value not in ICON_CHOICES:
        raise ValueError(f"Unknown icon. Allowed: {', '.join(ICON_CHOICES)}")
    return value


def _validate_category(value: str) -> str:
    value = (value or "").strip().lower()
    if value not in CATEGORY_CHOICES:
        raise ValueError(f"Unknown category. Allowed: {', '.join(CATEGORY_CHOICES)}")
    return value


class RoutineStepIn(BaseModel):
    action: str = Field(min_length=1, max_length=100)
    arguments: Dict[str, Any] = Field(default_factory=dict)
    label: Optional[str] = Field(default=None, max_length=MAX_STEP_LABEL)

    @field_validator("action")
    @classmethod
    def clean_action(cls, v: str) -> str:
        v = v.strip().lower()
        if not v:
            raise ValueError("Step action cannot be empty")
        return v

    @field_validator("label")
    @classmethod
    def clean_label(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        v = _clean_text(v)
        return v or None


class RoutineCreate(BaseModel):
    name: str = Field(min_length=2, max_length=60)
    description: str = Field(default="", max_length=300)
    icon: str = "sparkles"
    category: str = "general"
    steps: List[RoutineStepIn] = Field(min_length=1, max_length=MAX_STEPS)

    @field_validator("name")
    @classmethod
    def clean_name(cls, v: str) -> str:
        return _validate_name(v)

    @field_validator("description")
    @classmethod
    def clean_description(cls, v: str) -> str:
        return _validate_description(v)

    @field_validator("icon")
    @classmethod
    def valid_icon(cls, v: str) -> str:
        return _validate_icon(v)

    @field_validator("category")
    @classmethod
    def valid_category(cls, v: str) -> str:
        return _validate_category(v)


class RoutineUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=60)
    description: Optional[str] = Field(default=None, max_length=300)
    icon: Optional[str] = None
    category: Optional[str] = None
    steps: Optional[List[RoutineStepIn]] = Field(default=None, min_length=1, max_length=MAX_STEPS)

    @field_validator("name")
    @classmethod
    def clean_name(cls, v: Optional[str]) -> Optional[str]:
        return None if v is None else _validate_name(v)

    @field_validator("description")
    @classmethod
    def clean_description(cls, v: Optional[str]) -> Optional[str]:
        return None if v is None else _validate_description(v)

    @field_validator("icon")
    @classmethod
    def valid_icon(cls, v: Optional[str]) -> Optional[str]:
        return None if v is None else _validate_icon(v)

    @field_validator("category")
    @classmethod
    def valid_category(cls, v: Optional[str]) -> Optional[str]:
        return None if v is None else _validate_category(v)


class RoutineStepOut(BaseModel):
    action: str
    arguments: Dict[str, Any] = Field(default_factory=dict)
    label: Optional[str] = None
    level: str = "LEVEL_1_SAFE"
    allowed: bool = True
    reason: Optional[str] = None


class RoutineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str = ""
    icon: str = "sparkles"
    category: str = "general"
    is_builtin: bool = False
    steps: List[RoutineStepOut] = Field(default_factory=list)
    step_count: int = 0
    level: str = "LEVEL_1_SAFE"
    available: bool = True
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class RoutineToolArgOut(BaseModel):
    name: str
    type: str = "string"
    required: bool = False
    enum: List[str] = Field(default_factory=list)
    description: str = ""
    default: Any = None


class RoutineToolOut(BaseModel):
    name: str
    description: str = ""
    level: str
    allowed: bool = True
    args: List[RoutineToolArgOut] = Field(default_factory=list)
    app_choices: List[str] = Field(default_factory=list)


class RoutineRunStepOut(BaseModel):
    index: int
    action: str
    label: Optional[str] = None
    arguments: Dict[str, Any] = Field(default_factory=dict)
    status: str = "pending"
    message: Optional[str] = None


class RoutineRunOut(BaseModel):
    execution_id: str
    routine_id: int
    routine_name: str
    status: str = "running"
    current_step: int = 0
    total_steps: int = 0
    steps: List[RoutineRunStepOut] = Field(default_factory=list)
    pending_action: Optional[Dict[str, Any]] = None


class RoutineExecutionOut(RoutineRunOut):
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
