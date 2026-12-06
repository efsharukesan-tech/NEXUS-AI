from datetime import datetime, timezone
from sqlalchemy import Column, DateTime, Integer, String, Text
from app.database import Base


def _now():
    return datetime.now(timezone.utc)


class UserMemory(Base):
    """Long-term memory: survives Clear Chat. Separate from conversation history."""
    __tablename__ = "user_memories"

    id = Column(Integer, primary_key=True, index=True)
    category = Column(String(20), nullable=False, index=True)  # preference | note | project | fact
    content = Column(Text, nullable=False)
    created_at = Column(DateTime, default=_now)
    updated_at = Column(DateTime, default=_now, onupdate=_now)
