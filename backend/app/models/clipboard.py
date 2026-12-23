"""Opt-In Smart Clipboard & Error Watchman tables (Phase 7 Step 6).

Additive, non-destructive SQLite schema. Raw unredacted clipboard content is
never stored: events keep only a bounded redacted preview (or no preview at all
for blocked credential events).
"""
from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Integer, String, Text

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ClipboardSetting(Base):
    """Singleton (id=1) opt-in settings row. Both gates default to OFF."""

    __tablename__ = "clipboard_settings"

    id = Column(Integer, primary_key=True, default=1)
    enabled = Column(Boolean, nullable=False, default=False)
    toast_enabled = Column(Boolean, nullable=False, default=False)
    poll_interval_seconds = Column(Integer, nullable=False, default=5)
    max_chars = Column(Integer, nullable=False, default=12000)
    retention_hours = Column(Integer, nullable=False, default=24)
    ignored_apps_json = Column(Text, nullable=False, default="[]")
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow, nullable=False)


class ClipboardEvent(Base):
    """One classified clipboard snapshot. Blocked secret rows store no preview."""

    __tablename__ = "clipboard_events"

    id = Column(Integer, primary_key=True, index=True)
    content_hash = Column(String(64), nullable=False, index=True)
    # python_traceback | js_error | powershell_error | sql_error | json_invalid
    # | json_valid | shell_command | url | plain_text
    kind = Column(String(32), nullable=False, index=True)
    summary = Column(String(300), nullable=False, default="")
    redacted_preview = Column(Text, nullable=True)
    diagnostics_json = Column(Text, nullable=False, default="{}")
    secret_detected = Column(Boolean, nullable=False, default=False)
    # Rule names only — NEVER raw matched values.
    secret_labels_json = Column(Text, nullable=False, default="[]")
    # pending | dismissed | saved_to_inbox | blocked_secret
    status = Column(String(24), nullable=False, default="pending", index=True)
    capture_id = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=_utcnow, nullable=False, index=True)
    expires_at = Column(DateTime, nullable=True, index=True)
