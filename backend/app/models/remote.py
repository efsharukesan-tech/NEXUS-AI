"""Remote pairing codes and hashed device sessions (Phase 5 Step 3).

Security invariants:
- Pairing PINs are stored only as SHA-256 digests (`code_hash`) with a 5-minute TTL
  and single-use `used_at` timestamp.
- Session Bearer tokens are stored only as SHA-256 digests (`token_hash`); raw
  tokens are returned once on successful pairing and never persisted.
"""
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Integer, String

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class RemotePairingCode(Base):
    __tablename__ = "remote_pairing_codes"

    id = Column(Integer, primary_key=True, index=True)
    code_hash = Column(String(64), nullable=False, index=True)
    expires_at = Column(DateTime, nullable=False, index=True)
    used_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=_utcnow, nullable=False)


class RemoteSession(Base):
    __tablename__ = "remote_sessions"

    id = Column(Integer, primary_key=True, index=True)
    device_name = Column(String(80), nullable=False)
    token_hash = Column(String(64), nullable=False, unique=True, index=True)
    ip_address = Column(String(64), nullable=False, default="unknown")
    created_at = Column(DateTime, default=_utcnow, nullable=False)
    last_seen_at = Column(DateTime, default=_utcnow, nullable=False)
    expires_at = Column(DateTime, nullable=False, index=True)
    revoked_at = Column(DateTime, nullable=True)
