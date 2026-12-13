from datetime import datetime, timezone
from sqlalchemy import Column, DateTime, Integer, String, Text
from app.database import Base


class AgentMessage(Base):
    """AI-agent conversation memory. Separate from Phase 1 chat_messages, which is untouched."""
    __tablename__ = "agent_messages"

    id = Column(Integer, primary_key=True, index=True)
    conversation_id = Column(String(64), nullable=False, index=True, default="default")
    role = Column(String(20), nullable=False)  # user | assistant
    content = Column(Text, nullable=False)
    status = Column(String(30), nullable=True)  # reply | completed | requires_confirmation | blocked | executed ...
    tool_runs_json = Column(Text, nullable=True)  # tool metadata (no bulky data)
    plan_json = Column(Text, nullable=True)  # Phase 4 Step 2: plan snapshot incl. pending steps
    pending_json = Column(Text, nullable=True)  # Level 2 approval card
    pending_state = Column(String(20), nullable=True)  # waiting | approved | rejected | expired | blocked
    confirmation_id = Column(String(64), nullable=True, index=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))
