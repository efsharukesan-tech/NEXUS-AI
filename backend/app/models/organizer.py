"""Smart File Auto-Organizer tables (Phase 6 Step 4).

Three additive, non-destructive SQLite tables:
- `organizer_rules`: saved folder rules (extension map, ignore globs, min age, enabled flag).
- `organizer_runs`: one dry-run preview and its later apply / undo lifecycle.
- `organizer_moves`: per-file plan and outcome (src -> dst) for a run.

Nothing here executes anything on import or startup. Rules never auto-move files.
"""
from datetime import datetime, timezone

from sqlalchemy import BigInteger, Boolean, Column, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import relationship

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class OrganizerRule(Base):
    __tablename__ = "organizer_rules"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(120), nullable=False)
    source_dir = Column(String(500), nullable=False)
    category_map_json = Column(Text, nullable=False, default="{}")
    ignore_patterns_json = Column(Text, nullable=False, default="[]")
    min_age_hours = Column(Integer, nullable=False, default=0)
    enabled = Column(Boolean, nullable=False, default=False)
    last_run_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=_utcnow, nullable=False)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow, nullable=False)

    runs = relationship("OrganizerRun", back_populates="rule")


class OrganizerRun(Base):
    __tablename__ = "organizer_runs"

    id = Column(Integer, primary_key=True, index=True)
    rule_id = Column(
        Integer,
        ForeignKey("organizer_rules.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    source_dir = Column(String(500), nullable=False)
    # preview | applied | reverted | partial_error
    status = Column(String(24), nullable=False, default="preview", index=True)
    planned_count = Column(Integer, nullable=False, default=0)
    moved_count = Column(Integer, nullable=False, default=0)
    skipped_count = Column(Integer, nullable=False, default=0)
    error_count = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, default=_utcnow, nullable=False, index=True)
    reverted_at = Column(DateTime, nullable=True)

    rule = relationship("OrganizerRule", back_populates="runs")
    moves = relationship(
        "OrganizerMove",
        back_populates="run",
        cascade="all, delete-orphan",
        order_by="OrganizerMove.id",
    )


class OrganizerMove(Base):
    __tablename__ = "organizer_moves"

    id = Column(Integer, primary_key=True, index=True)
    run_id = Column(
        Integer,
        ForeignKey("organizer_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    src_path = Column(String(1000), nullable=False)
    dst_path = Column(String(1000), nullable=False, default="")
    category = Column(String(64), nullable=False, default="")
    size_bytes = Column(BigInteger, nullable=False, default=0)
    # planned | moved | reverted | skipped | error
    status = Column(String(16), nullable=False, default="planned", index=True)
    error_message = Column(Text, nullable=True)

    run = relationship("OrganizerRun", back_populates="moves")
