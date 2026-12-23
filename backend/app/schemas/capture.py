"""Request/response schemas for the Quick Capture Inbox (Phase 7 Step 2)."""
from datetime import datetime
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

CaptureKind = Literal["note", "link", "snippet", "idea"]
CaptureSource = Literal["desktop", "mobile", "mcp"]


class CaptureCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Optional[CaptureKind] = None
    title: Optional[str] = Field(default=None, max_length=200)
    content: Optional[str] = Field(default=None, max_length=50_000)
    url: Optional[str] = Field(default=None, max_length=1000)
    tags: Optional[List[str]] = None
    pinned: bool = False


class CaptureUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Optional[CaptureKind] = None
    title: Optional[str] = Field(default=None, max_length=200)
    content: Optional[str] = Field(default=None, max_length=50_000)
    url: Optional[str] = Field(default=None, max_length=1000)
    tags: Optional[List[str]] = None
    pinned: Optional[bool] = None
    archived: Optional[bool] = None


class CaptureOut(BaseModel):
    id: int
    kind: CaptureKind
    title: str
    content: str
    url: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    source: CaptureSource
    pinned: bool = False
    archived: bool = False
    knowledge_doc_id: Optional[int] = None
    indexed: bool = False
    created_at: datetime
    updated_at: datetime


class CaptureListOut(BaseModel):
    items: List[CaptureOut] = Field(default_factory=list)
    counts: Dict[str, int] = Field(default_factory=dict)
    total: int = 0
