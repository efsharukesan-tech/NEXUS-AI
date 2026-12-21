"""Request/response schemas for the Smart File Auto-Organizer (Phase 6 Step 4)."""
from datetime import datetime
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator


class OrganizerPresetsOut(BaseModel):
    downloads: str
    desktop: str


class OrganizerDefaultsOut(BaseModel):
    presets: OrganizerPresetsOut
    category_map: Dict[str, List[str]]
    ignore_patterns: List[str] = Field(default_factory=list)
    min_age_hours: int = 0
    in_progress_extensions: List[str] = Field(default_factory=list)


class OrganizerRuleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    source_dir: str = Field(min_length=1, max_length=500)
    category_map: Optional[Dict[str, List[str]]] = None
    ignore_patterns: Optional[List[str]] = None
    min_age_hours: int = Field(default=0, ge=0, le=87600)
    enabled: bool = False

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("Rule name cannot be empty.")
        return cleaned

    @field_validator("source_dir")
    @classmethod
    def clean_source(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Folder path cannot be empty.")
        return cleaned


class OrganizerRuleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    source_dir: Optional[str] = Field(default=None, min_length=1, max_length=500)
    category_map: Optional[Dict[str, List[str]]] = None
    ignore_patterns: Optional[List[str]] = None
    min_age_hours: Optional[int] = Field(default=None, ge=0, le=87600)
    enabled: Optional[bool] = None

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("Rule name cannot be empty.")
        return cleaned

    @field_validator("source_dir")
    @classmethod
    def clean_source(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Folder path cannot be empty.")
        return cleaned


class OrganizerRuleOut(BaseModel):
    id: int
    name: str
    source_dir: str
    category_map: Dict[str, List[str]] = Field(default_factory=dict)
    ignore_patterns: List[str] = Field(default_factory=list)
    min_age_hours: int = 0
    enabled: bool = False
    last_run_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


class OrganizerPreviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_dir: Optional[str] = Field(default=None, max_length=500)
    rule_id: Optional[int] = Field(default=None, gt=0)
    category_map: Optional[Dict[str, List[str]]] = None
    ignore_patterns: Optional[List[str]] = None
    min_age_hours: Optional[int] = Field(default=None, ge=0, le=87600)

    @model_validator(mode="after")
    def need_folder(self) -> "OrganizerPreviewIn":
        if self.rule_id is None and not (self.source_dir and self.source_dir.strip()):
            raise ValueError("source_dir is required when no rule_id is selected.")
        return self


class OrganizerConfirmIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirm: StrictBool = False


MoveStatus = Literal["planned", "moved", "reverted", "skipped", "error"]
RunStatus = Literal["preview", "applied", "reverted", "partial_error"]


class OrganizerMoveOut(BaseModel):
    id: int
    run_id: int
    name: str
    src_path: str
    dst_path: str
    category: str
    size_bytes: int = 0
    status: MoveStatus
    error_message: Optional[str] = None


class OrganizerRunSummaryOut(BaseModel):
    id: int
    rule_id: Optional[int] = None
    source_dir: str
    status: RunStatus
    planned_count: int = 0
    moved_count: int = 0
    skipped_count: int = 0
    error_count: int = 0
    created_at: datetime
    reverted_at: Optional[datetime] = None
    category_breakdown: Dict[str, int] = Field(default_factory=dict)


class OrganizerRunDetailOut(OrganizerRunSummaryOut):
    moves: List[OrganizerMoveOut] = Field(default_factory=list)
