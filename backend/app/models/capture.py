"""Quick Capture Inbox table (Phase 7 Step 2).

Additive, non-destructive SQLite table for notes, links, code snippets and
ideas dropped from the desktop or the mobile companion. Each active capture is
linked to one row in the existing `knowledge_documents` RAG table through
`knowledge_doc_id` so it is immediately searchable through the Local Knowledge
Engine.
"""
from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class CaptureItem(Base):
    __tablename__ = "capture_items"

    id = Column(Integer, primary_key=True, index=True)
    # note | link | snippet | idea
    kind = Column(String(16), nullable=False, default="note", index=True)
    title = Column(String(200), nullable=True)
    content = Column(Text, nullable=False, default="")
    url = Column(String(1000), nullable=True)
    tags_json = Column(Text, nullable=False, default="[]")
    # desktop | mobile
    source = Column(String(16), nullable=False, default="desktop")
    pinned = Column(Boolean, nullable=False, default=False, index=True)
    archived = Column(Boolean, nullable=False, default=False, index=True)
    knowledge_doc_id = Column(
        Integer,
        ForeignKey("knowledge_documents.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    created_at = Column(DateTime, default=_utcnow, nullable=False, index=True)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow, nullable=False)
