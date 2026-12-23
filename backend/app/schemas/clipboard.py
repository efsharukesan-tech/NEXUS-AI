"""Request/response schemas for the Opt-In Smart Clipboard Watchman (Phase 7 Step 6)."""
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field


class ClipboardSettingsOut(BaseModel):
    id: int
    enabled: bool = False
    toast_enabled: bool = False
    poll_interval_seconds: int = 5
    max_chars: int = 12000
    retention_hours: int = 24
    ignored_apps: List[str] = Field(default_factory=list)
    updated_at: Optional[str] = None


class ClipboardSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: Optional[bool] = None
    toast_enabled: Optional[bool] = None
    poll_interval_seconds: Optional[int] = Field(default=None, ge=2, le=60)
    max_chars: Optional[int] = Field(default=None, ge=64, le=50000)
    retention_hours: Optional[int] = Field(default=None, ge=1, le=720)
    ignored_apps: Optional[List[str]] = Field(default=None, max_length=50)


class ClipboardEventOut(BaseModel):
    id: int
    kind: str
    summary: str = ""
    redacted_preview: Optional[str] = None
    diagnostics: Dict[str, Any] = Field(default_factory=dict)
    secret_detected: bool = False
    secret_labels: List[str] = Field(default_factory=list)
    status: str = "pending"
    capture_id: Optional[int] = None
    created_at: Optional[str] = None
    expires_at: Optional[str] = None


class ClipboardEventsOut(BaseModel):
    events: List[ClipboardEventOut] = Field(default_factory=list)
    total: int = 0
    pending_count: int = 0
    blocked_secret_count: int = 0


class ClipboardAnalyzeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=200_000)
    source_app: Optional[str] = Field(default=None, max_length=200)
    save: bool = False


class ClipboardAnalyzeOut(BaseModel):
    kind: Optional[str] = None
    summary: str = ""
    redacted_preview: Optional[str] = None
    diagnostics: Dict[str, Any] = Field(default_factory=dict)
    secret_detected: bool = False
    secret_labels: List[str] = Field(default_factory=list)
    has_secret: bool = False
    saved: bool = False
    duplicate: bool = False
    skipped_reason: Optional[str] = None
    event: Optional[ClipboardEventOut] = None


class ClipboardFormatJsonOut(BaseModel):
    event_id: int
    formatted_json: str
    redacted: bool = True


class ClipboardSaveInboxOut(BaseModel):
    event: ClipboardEventOut
    capture: Dict[str, Any] = Field(default_factory=dict)
    indexed: bool = False
    already_saved: bool = False


class ClipboardDiagnoseOut(BaseModel):
    event_id: int
    kind: str
    summary: str = ""
    diagnosis: str = ""
    hints: List[str] = Field(default_factory=list)
    suggested_actions: List[str] = Field(default_factory=list)
    risk_flags: List[str] = Field(default_factory=list)
    exception_type: Optional[str] = None
    file: Optional[str] = None
    line: Optional[int] = None
    offline: bool = True
    used_ai: bool = False
    ai_explanation: Optional[str] = None
    redacted: bool = True


class ClipboardDismissOut(BaseModel):
    event: ClipboardEventOut


class ClipboardDeleteOut(BaseModel):
    deleted: bool = True
    id: int


class ClipboardPurgeOut(BaseModel):
    purged: int = 0
