"""Request/response schemas for the Temporal Personal Memory Graph (Phase 8 Step 2)."""
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field


class MemoryFactCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subject: str
    predicate: str
    object_value: str
    entity_type: str = "note"
    cardinality: Optional[str] = None
    source_type: str = "manual"
    source_id: Optional[int] = None
    source_excerpt: Optional[str] = None
    confidence: float = 1.0
    tags: List[str] = Field(default_factory=list)
    valid_from: Optional[str] = None
    supersede_existing: bool = False


class MemoryRetractIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: Optional[str] = None


class MemoryExtractIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = ""


class MemoryIngestCaptureIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    apply: bool = False
    supersede_existing: bool = False


class MemoryWriteOut(BaseModel):
    status: str
    created: bool = False
    duplicate: bool = False
    fact: Optional[Dict[str, Any]] = None
    conflicting_facts: List[Dict[str, Any]] = Field(default_factory=list)
    superseded_facts: List[Dict[str, Any]] = Field(default_factory=list)
    superseded_count: int = 0
    message: str = ""


class MemoryFactsOut(BaseModel):
    facts: List[Dict[str, Any]] = Field(default_factory=list)
    count: int = 0
    status_filter: str = "active"
    limit: int = 50


class MemoryAsOfOut(BaseModel):
    as_of: str
    facts: List[Dict[str, Any]] = Field(default_factory=list)
    count: int = 0


class MemoryTimelineOut(BaseModel):
    fact_id: Optional[int] = None
    subject: str = ""
    predicate: str = ""
    chain: List[Dict[str, Any]] = Field(default_factory=list)
    count: int = 0


class MemoryGraphOut(BaseModel):
    nodes: List[Dict[str, Any]] = Field(default_factory=list)
    edges: List[Dict[str, Any]] = Field(default_factory=list)
    counts: Dict[str, int] = Field(default_factory=dict)


class MemoryExtractOut(BaseModel):
    candidates: List[Dict[str, Any]] = Field(default_factory=list)
    count: int = Field(default=0)


class MemoryIngestCaptureOut(BaseModel):
    capture_id: int
    capture_title: str = ""
    applied: bool = False
    candidates: List[Dict[str, Any]] = Field(default_factory=list)
    count: int = 0
    results: List[Dict[str, Any]] = Field(default_factory=list)
    counts: Dict[str, int] = Field(default_factory=dict)
