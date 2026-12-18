"""API shapes for Phase 5 Step 1 observability, evaluation and replay."""
from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class ObservabilityToolOut(BaseModel):
    tool_name: str
    calls: int = 0
    failures: int = 0
    success_rate: float = 0.0
    avg_latency_ms: float = 0.0


class ObservabilitySummaryOut(BaseModel):
    total_executions: int = 0
    completed_executions: int = 0
    success_rate: float = 0.0
    avg_workflow_duration_ms: float = 0.0
    approvals_required: int = 0
    approvals_approved: int = 0
    approvals_cancelled: int = 0
    level3_blocked: int = 0
    tools: List[ObservabilityToolOut] = Field(default_factory=list)


class ExecutionStepOut(BaseModel):
    step_index: int
    tool_name: str
    arguments: Dict[str, Any] = Field(default_factory=dict)
    status: str
    permission_level: Optional[int] = None
    approval_required: bool = False
    approval_granted: bool = False
    approval_rejected: bool = False
    duration_ms: int = 0
    error_message: Optional[str] = None
    message: str = ""


class ExecutionOut(BaseModel):
    execution_id: str
    conversation_id: str = "default"
    source: str = "chat"
    replayed_from_execution_id: Optional[str] = None
    routine_id: Optional[int] = None
    routine_name: Optional[str] = None
    command: str = ""
    status: str
    duration_ms: int = 0
    error_message: Optional[str] = None
    approval_required: bool = False
    approval_granted: bool = False
    approval_rejected: bool = False
    pending_action: Optional[Dict[str, Any]] = None
    step_count: int = 0
    steps: List[ExecutionStepOut] = Field(default_factory=list)
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
