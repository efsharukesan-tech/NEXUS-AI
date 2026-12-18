"""API shapes for the local knowledge base (Phase 5 Step 2)."""
from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


class KnowledgeDocumentOut(BaseModel):
    id: int
    title: str
    source_path: str
    file_type: str
    chunk_count: int
    char_count: int
    created_at: datetime
    updated_at: Optional[datetime] = None


class KnowledgeTextIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1)
    source_path: Optional[str] = Field(default=None, max_length=500)

    @field_validator("title")
    @classmethod
    def title_not_blank(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("Title cannot be empty")
        return cleaned

    @field_validator("text")
    @classmethod
    def text_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Text cannot be empty")
        return value


class KnowledgeSearchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=500)
    top_k: int = Field(default=4, ge=1, le=10)

    @field_validator("query")
    @classmethod
    def query_not_blank(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("Search query cannot be empty")
        return cleaned


class KnowledgeSearchHitOut(BaseModel):
    document_id: int
    title: str
    source_path: str
    file_type: str
    chunk_index: int
    content: str
    token_count: int
    score: float
    citation: str


class KnowledgeSearchOut(BaseModel):
    query: str
    top_k: int
    count: int
    results: List[KnowledgeSearchHitOut] = Field(default_factory=list)
