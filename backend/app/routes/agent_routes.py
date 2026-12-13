import json
from datetime import datetime
from functools import lru_cache
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

from app.ai.agent_service import AgentService, PendingExpired, PendingNotFound, build_plan
from app.ai.conversation_store import ConversationStore
from app.ai.memory_store import MemoryRejected, MemoryStore
from app.ai.openai_service import AIServiceError, get_ai_service
from app.database import get_db

router = APIRouter(prefix="/api/ai", tags=["ai-agent"])

CONV_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"


class AgentRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    conversation_id: str = Field(default="default", pattern=CONV_PATTERN)

    @field_validator("message")
    @classmethod
    def not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Message cannot be empty")
        return v


class ConfirmRequest(BaseModel):
    # Only an id and yes/no. Extra fields are rejected so an action can never be changed here.
    model_config = ConfigDict(extra="forbid")
    confirmation_id: str = Field(min_length=8, max_length=64)
    confirmed: bool


class ToolRunOut(BaseModel):
    action: str
    arguments: dict = {}
    status: str
    success: bool
    message: str = ""
    permission_level: Optional[str] = None
    data: Any = None


class PendingActionOut(BaseModel):
    confirmation_id: str
    action: str
    arguments: dict
    description: str
    permission_level: Optional[str] = None
    expires_in_seconds: int


class PlanStepOut(BaseModel):
    step: int
    action: str
    summary: str
    status: str  # completed | waiting_confirmation | pending | blocked | failed | cancelled | skipped


class AgentResponse(BaseModel):
    status: str  # reply | completed | requires_confirmation | blocked | error
    reply: str
    requires_confirmation: bool = False
    pending_action: Optional[PendingActionOut] = None
    tool_runs: list[ToolRunOut] = []
    plan: list[PlanStepOut] = []  # filled when a turn has 2+ steps
    model: Optional[str] = None


class ConfirmResponse(BaseModel):
    status: str  # executed | failed | rejected | blocked
    message: str
    tool_run: Optional[ToolRunOut] = None
    plan: list[PlanStepOut] = []
    # Phase 4 Step 2: the workflow may pause again at the next Level 2 action.
    pending_action: Optional[PendingActionOut] = None
    requires_confirmation: bool = False


class MessageOut(BaseModel):
    id: int
    role: str
    content: str
    status: Optional[str] = None
    tool_runs: list[ToolRunOut] = []
    plan: list[PlanStepOut] = []
    pending_action: Optional[PendingActionOut] = None
    pending_state: Optional[str] = None  # waiting | approved | rejected | expired | blocked
    created_at: datetime


class MemoryCreate(BaseModel):
    category: Literal["preference", "note", "project", "fact"] = "note"
    content: str = Field(min_length=1, max_length=300)


class MemoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    category: str
    content: str
    created_at: datetime
    updated_at: Optional[datetime] = None


@lru_cache
def get_agent_service() -> AgentService:
    return AgentService(get_ai_service())


# ---------------- agent ----------------
@router.post("/agent", response_model=AgentResponse)
def agent(data: AgentRequest, db: Session = Depends(get_db), svc: AgentService = Depends(get_agent_service)):
    memory = ConversationStore(db)
    history = memory.recent_for_llm(data.conversation_id)  # read BEFORE saving the new message
    try:
        result = svc.run(db, data.message, history, conversation_id=data.conversation_id)
    except AIServiceError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message)  # nothing saved on failure
    memory.add(data.conversation_id, "user", data.message)
    memory.add(data.conversation_id, "assistant", result["reply"], status=result["status"],
               tool_runs=result["tool_runs"], pending=result.get("pending_action"),
               plan=result.get("plan"))
    return result


@router.post("/agent/confirm", response_model=ConfirmResponse)
def agent_confirm(data: ConfirmRequest, db: Session = Depends(get_db),
                  svc: AgentService = Depends(get_agent_service)):
    memory = ConversationStore(db)
    row = memory.find_by_confirmation(data.confirmation_id)
    try:
        result = svc.confirm(db, data.confirmation_id, data.confirmed)
    except (PendingNotFound, PendingExpired) as e:
        if row and row.pending_state == "waiting":
            memory.set_state(row, "expired")
        if isinstance(e, PendingExpired):
            raise HTTPException(status_code=410, detail="That approval request expired. Ask NEXUS again.")
        raise HTTPException(status_code=404, detail="No pending action with that id (already used or unknown).")
    if row:
        state = {"executed": "approved", "failed": "approved", "rejected": "rejected"}.get(
            result["status"], "blocked")
        memory.set_state(row, state)
        runs = result.get("tool_runs") or []
        plan = result.get("plan") or []
        memory.replace_runs(row, runs, plan)  # keep the original card's plan truthful
        memory.add(row.conversation_id, "assistant", result["message"], status=result["status"],
                   tool_runs=[result["tool_run"]] if result["tool_run"] else None,
                   pending=result.get("pending_action"))
    return {**result, "plan": result.get("plan") or []}


def _to_out(row, svc: AgentService, memory: ConversationStore) -> MessageOut:
    state = row.pending_state
    if row.pending_json and state == "waiting":
        if not svc.approval_alive(memory.db, row.confirmation_id):
            memory.set_state(row, "expired")  # approval used, cleared, or past its time window
            state = "expired"
    runs = json.loads(row.tool_runs_json) if row.tool_runs_json else []
    plan = json.loads(row.plan_json) if row.plan_json else build_plan(runs, state)
    return MessageOut(
        id=row.id, role=row.role, content=row.content, status=row.status,
        tool_runs=runs, plan=plan,
        pending_action=json.loads(row.pending_json) if row.pending_json else None,
        pending_state=state, created_at=row.created_at,
    )


@router.get("/agent/history", response_model=list[MessageOut])
def agent_history(conversation_id: str = Query("default", pattern=CONV_PATTERN),
                  limit: int = Query(100, ge=1, le=500),
                  db: Session = Depends(get_db), svc: AgentService = Depends(get_agent_service)):
    memory = ConversationStore(db)
    return [_to_out(r, svc, memory) for r in memory.list(conversation_id, limit)]


@router.delete("/agent/history")
def agent_clear(conversation_id: str = Query("default", pattern=CONV_PATTERN),
                db: Session = Depends(get_db), svc: AgentService = Depends(get_agent_service)):
    deleted, pending_ids = ConversationStore(db).clear(conversation_id)  # long-term memories are NOT touched
    for cid in pending_ids:
        svc.store.discard(cid)  # legacy in-memory entries, if any
    svc.cancel_workflows(db, conversation_id)  # durable approvals of a cleared chat are dead
    return {"deleted": deleted}


# ---------------- long-term memory (direct UI management) ----------------
@router.get("/memories", response_model=list[MemoryOut])
def list_memories(category: Optional[Literal["preference", "note", "project", "fact"]] = None,
                  db: Session = Depends(get_db)):
    return MemoryStore(db).list(category)


@router.post("/memories", response_model=MemoryOut, status_code=201)
def create_memory(data: MemoryCreate, db: Session = Depends(get_db)):
    try:
        row, _ = MemoryStore(db).add(data.category, data.content)
    except MemoryRejected as e:
        raise HTTPException(status_code=422, detail=str(e))
    return row


@router.delete("/memories/{memory_id}", status_code=204)
def delete_memory(memory_id: int, db: Session = Depends(get_db)):
    if not MemoryStore(db).delete(memory_id):
        raise HTTPException(status_code=404, detail="Memory not found")
    return Response(status_code=204)
