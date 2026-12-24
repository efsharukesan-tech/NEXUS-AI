"""Temporal Personal Memory Graph tables (Phase 8 Step 2).

Two additive, non-destructive SQLite tables:
- `memory_facts`: time-bounded facts with normalization keys, conflict-safe
  superseding links and bounded source metadata.
- `memory_edges`: explicit relationships between facts (`supersedes`,
  `related_to`, `depends_on`, `contradicts`).

No rows are seeded by schema creation. Secrets are rejected by the service
before any row is constructed or written.
"""
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Float, ForeignKey, Integer, String, Text

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class MemoryFact(Base):
    __tablename__ = "memory_facts"

    id = Column(Integer, primary_key=True, index=True)
    subject = Column(String(200), nullable=False)
    subject_key = Column(String(200), nullable=False, index=True)
    predicate = Column(String(200), nullable=False)
    predicate_key = Column(String(200), nullable=False, index=True)
    object_value = Column(Text, nullable=False)
    # preference | decision | project | tool | person | schedule | note
    entity_type = Column(String(20), nullable=False, default="note", index=True)
    # single | multi
    cardinality = Column(String(12), nullable=False, default="single")
    # active | superseded | retracted
    status = Column(String(16), nullable=False, default="active", index=True)
    valid_from = Column(DateTime, nullable=False, index=True)
    valid_to = Column(DateTime, nullable=True, index=True)
    superseded_by_id = Column(
        Integer,
        ForeignKey("memory_facts.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    # manual | capture | mcp | reminder
    source_type = Column(String(16), nullable=False, default="manual", index=True)
    source_id = Column(Integer, nullable=True)
    source_excerpt = Column(Text, nullable=True)
    confidence = Column(Float, nullable=False, default=1.0)
    tags_json = Column(Text, nullable=False, default="[]")
    created_at = Column(DateTime, default=_utcnow, nullable=False, index=True)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow, nullable=False)


class MemoryEdge(Base):
    __tablename__ = "memory_edges"

    id = Column(Integer, primary_key=True, index=True)
    from_fact_id = Column(
        Integer,
        ForeignKey("memory_facts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    to_fact_id = Column(
        Integer,
        ForeignKey("memory_facts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # supersedes | related_to | depends_on | contradicts
    relation = Column(String(20), nullable=False, index=True)
    note = Column(Text, nullable=True)
    created_at = Column(DateTime, default=_utcnow, nullable=False, index=True)
