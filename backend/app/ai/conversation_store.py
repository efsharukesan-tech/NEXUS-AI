"""SQLite conversation memory for the AI agent."""
import json
from typing import List, Optional, Tuple

from sqlalchemy import delete, inspect, select, text
from sqlalchemy.orm import Session

from app.models.agent_message import AgentMessage

MAX_HISTORY_MESSAGES = 20  # ~10 turns sent to the model
MAX_CONTENT_CHARS = 1000


def ensure_schema(bind) -> None:
    """Create the table and add the Phase 4 Step 2 column to older databases.

    Idempotent and non-destructive: existing rows and columns are never touched.
    Also called once at startup from `app.main`, so an old database is upgraded
    before the first request instead of during it. No process-level caching, so a
    reconstructed engine (tests, reloads) can never skip its own migration.
    """
    AgentMessage.__table__.create(bind=bind, checkfirst=True)
    columns = {c["name"] for c in inspect(bind).get_columns(AgentMessage.__tablename__)}
    if "plan_json" not in columns:
        with bind.begin() as conn:
            conn.execute(text("ALTER TABLE agent_messages ADD COLUMN plan_json TEXT"))


def _ensure_table(db: Session) -> None:
    ensure_schema(db.get_bind())


def _tool_note(runs: list) -> str:
    parts = []
    for r in runs:
        args = ", ".join(f"{k}={v}" for k, v in (r.get("arguments") or {}).items())
        parts.append(f"{r.get('action')}({args}) -> {r.get('status')}")
    return " [tools: " + "; ".join(parts) + "]" if parts else ""


def _slim(runs: Optional[list]) -> Optional[list]:
    slim = [{k: v for k, v in r.items() if k != "data"} for r in (runs or [])]
    return slim or None


class ConversationStore:
    def __init__(self, db: Session):
        self.db = db
        _ensure_table(db)

    def add(self, conversation_id: str, role: str, content: str, status: Optional[str] = None,
            tool_runs: Optional[list] = None, pending: Optional[dict] = None,
            plan: Optional[list] = None) -> AgentMessage:
        row = AgentMessage(
            conversation_id=conversation_id, role=role, content=content, status=status,
            tool_runs_json=json.dumps(_slim(tool_runs)) if tool_runs else None,
            plan_json=json.dumps(plan) if plan else None,
            pending_json=json.dumps(pending) if pending else None,
            pending_state="waiting" if pending else None,
            confirmation_id=pending["confirmation_id"] if pending else None,
        )
        self.db.add(row)
        self.db.commit()
        self.db.refresh(row)
        return row

    def list(self, conversation_id: str, limit: int = 200) -> List[AgentMessage]:
        rows = self.db.scalars(
            select(AgentMessage).where(AgentMessage.conversation_id == conversation_id)
            .order_by(AgentMessage.id.desc()).limit(limit)
        ).all()
        return list(reversed(rows))

    def recent_for_llm(self, conversation_id: str, limit: int = MAX_HISTORY_MESSAGES) -> List[dict]:
        """Only this conversation, only the last `limit` messages, plain text + a short tool note."""
        out: List[dict] = []
        for r in self.list(conversation_id, limit):
            text_content = r.content[:MAX_CONTENT_CHARS]
            if r.role == "assistant" and r.tool_runs_json:
                text_content += _tool_note(json.loads(r.tool_runs_json))
            out.append({"role": r.role, "content": text_content})
        while out and out[0]["role"] != "user":  # window must start with a user message
            out.pop(0)
        return out

    def find_by_confirmation(self, confirmation_id: str) -> Optional[AgentMessage]:
        return self.db.scalars(
            select(AgentMessage).where(AgentMessage.confirmation_id == confirmation_id)
        ).first()

    def set_state(self, row: AgentMessage, state: str) -> None:
        row.pending_state = state
        self.db.commit()

    def replace_runs(self, row: AgentMessage, runs: Optional[list], plan: Optional[list] = None) -> list:
        """After a resume, replace the stored runs/plan with the full workflow truth."""
        stored = _slim(runs) or []
        row.tool_runs_json = json.dumps(stored) if stored else None
        if plan is not None:
            row.plan_json = json.dumps(plan) if plan else None
        self.db.commit()
        return stored

    def replace_pending_run(self, row: AgentMessage, new_run: Optional[dict]) -> list:
        """Kept for compatibility: swap the waiting step for its real outcome."""
        runs = json.loads(row.tool_runs_json) if row.tool_runs_json else []
        for i in range(len(runs) - 1, -1, -1):
            if runs[i].get("status") == "confirmation_required":
                if new_run is None:
                    runs[i] = {**runs[i], "status": "cancelled", "success": False, "message": "Cancelled by you."}
                else:
                    runs[i] = {k: v for k, v in new_run.items() if k != "data"}
                break
        row.tool_runs_json = json.dumps(runs) if runs else None
        self.db.commit()
        return runs

    def clear(self, conversation_id: str) -> Tuple[int, List[str]]:
        rows = self.list(conversation_id, limit=100000)
        pending_ids = [r.confirmation_id for r in rows if r.confirmation_id]
        self.db.execute(delete(AgentMessage).where(AgentMessage.conversation_id == conversation_id))
        self.db.commit()
        return len(rows), pending_ids
